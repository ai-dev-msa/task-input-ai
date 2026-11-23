from __future__ import annotations

import json, re
import difflib
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any

from alokasi_agent.llm import complete as default_complete
from alokasi_agent.llm import to_openai_tools
from alokasi_agent.prompt import build_system_prompt, parse_summary, parse_update_summary
from alokasi_agent.schema import (
  CREATE_ALOKASI_TOOL, 
  FIND_EMPLOYEE_TOOL,
  FIND_PROJECT_TOOL,
  OPTIONAL_FIELDS,
  validate_arguments, 
  CHECK_PROJECT_TOOL, 
  CHECK_EMPLOYEE_TOOL,
  FIND_ALOKASI_TOOL,
  UPDATE_ALOKASI_TOOL,
  validate_update_arguments,
  times_in_order,
  )

MAX_ROUNDS = 6

# One-shot reminder appended when a plain-text reply asks about the optional end time.
_ASK_NUDGE = (
    "Hanya 5 field wajib yang boleh ditanyakan. Isi jam_selesai dengan null "
    "dan lanjut ke konfirmasi, kecuali user sudah menulis waktu berakhir "
    "yang ambigu atau tidak valid. Jawab ulang."
)


def _asks_about_jam_selesai(reply: str | None) -> bool:
    """True when a reply is a question that mentions the optional end time."""
    text = (reply or "").lower().replace("_", " ")
    return "?" in text and "jam selesai" in text


def _alokasi_calls(message: dict[str, Any]) -> list[dict[str, Any]]:
    """Every create_alokasi tool call in the model's reply (FR-08: one per row).

    The tool list only offers create_alokasi, but a stray call to any other
    function is ignored rather than treated as a row.
    """
    calls = message.get("tool_calls") or []
    return [
        tc
        for tc in calls
        if (tc.get("function") or {}).get("name") == "create_alokasi"
    ]

def _project_check_calls( #cek keberadaan proyek
    message: dict[str, Any]
) -> list[dict[str, Any]]:
    """Ambil tool call khusus pengecekan keberadaan proyek."""
    calls = message.get("tool_calls") or []
    return [
        tc
        for tc in calls
        if (tc.get("function") or {}).get("name") == "check_project"
    ]

def _employee_check_calls( #cek keberadaan karyawan
    message: dict[str, Any]
) -> list[dict[str, Any]]:
    """Ambil tool call khusus pengecekan keberadaan karyawan."""
    calls = message.get("tool_calls") or []
    return [
        tc
        for tc in calls
        if (tc.get("function") or {}).get("name") == "check_employee"
    ]

def _find_calls(message: dict[str, Any]) -> list[tuple[str, str, str]]:
    """(tool_call id, function name, name) for every find_* call in the reply."""
    found: list[tuple[str, str, str]] = []
    for tc in message.get("tool_calls") or []:
        function = tc.get("function") or {}
        if function.get("name") not in ("find_employee", "find_project"):
            continue
        try:
            raw = json.loads(function.get("arguments") or "")
        except json.JSONDecodeError:
            raw = {}
        value = str(raw.get("name", "")) if isinstance(raw, dict) else ""
        found.append((tc.get("id", ""), function["name"], value.strip()))
    return found

def _find_alokasi_calls(message: dict[str, Any]) -> list[dict[str, Any]]:
    """Every find_alokasi tool call in the model's reply."""
    return [
        tc
        for tc in message.get("tool_calls") or []
        if (tc.get("function") or {}).get("name") == "find_alokasi"
    ]

def _update_calls(message: dict[str, Any]) -> list[dict[str, Any]]:
    """Every update_alokasi tool call in the model's reply."""
    return [
        tc
        for tc in message.get("tool_calls") or []
        if (tc.get("function") or {}).get("name") == "update_alokasi"
    ]

def _confirmed_update(history: Sequence[dict[str, Any]]) -> dict[str, Any] | None:
    """Parsed update confirmation from the last assistant message, or None."""
    for turn in reversed(history):
        if turn.get("role") == "assistant":
            return parse_update_summary(turn.get("content"))
    return None

_LISTED_ID = re.compile(r"ID\s+(\S+)\s*\|")


def _listed_ids(history: Sequence[dict[str, Any]]) -> set[str]:
    """id_edit values the assistant has already shown in this conversation."""
    ids: set[str] = set()
    for turn in history:
        if turn.get("role") == "assistant":
            ids.update(_LISTED_ID.findall(turn.get("content") or ""))
    return ids


def _update_guard_errors(arguments: str, confirmed: dict[str, Any] | None, listed_ids: set[str]) -> list[str]:
    """Hard guards on a schema-valid update call. [] = it matches the confirmation."""
    if confirmed is None:
        return [
            "Belum ada konfirmasi ubahan dari user. Tampilkan baris "
            "ubahan (dengan Jam: dan Ubah:) lalu minta konfirmasi."
        ]
    args = json.loads(arguments)
    errors: list[str] = []

    if args["id_edit"].strip() != confirmed["id_edit"]:
        errors.append(
            f'id_edit {args["id_edit"]!r} berbeda dari konfirmasi '
            f'({confirmed["id_edit"]})'
        )

    if args["id_edit"].strip() not in listed_ids:
        errors.append(
            f'id_edit {args["id_edit"]!r} tidak pernah ditampilkan dari hasil pencarian'
        )

    def clean(value: Any) -> str:
        return str(value).strip().rstrip(".").strip()

    sent = {key: clean(value) for key, value in args.items() if key != "id_edit"}
    want = {key: clean(value) for key, value in confirmed["changes"].items()}
    if sent != want:
        errors.append(
            "Isi ubahan berbeda dari konfirmasi. Konfirmasi: "
            f"{json.dumps(want, ensure_ascii=False)}. Kirim ulang persis seperti itu."
        )

    mulai = sent.get("jam_mulai") or confirmed["jam_mulai"]
    selesai = sent.get("jam_selesai") or confirmed["jam_selesai"]
    if mulai and selesai and not times_in_order(mulai, selesai):
        errors.append(f"jam_selesai harus setelah jam_mulai, dapat {mulai} - {selesai}")
    return errors

TOP_ROWS = 3

def _hhmm(value: Any) -> str:
    """MIS sends '08:30:00'; the confirmation line and parser use 'HH:MM'."""
    text = str(value or "").strip()
    return text[:5] if re.fullmatch(r"\d{2}:\d{2}(:\d{2})?", text) else text

def _lookup_alokasi_result(tc: dict[str, Any], lookup: Any) -> str:
    """Tool result for one find_alokasi call: facts only, like _resolve_name."""
    if lookup is None:
        return "RESULT: lookup alokasi unavailable."
    try:
        args = json.loads((tc.get("function") or {}).get("arguments") or "")
    except json.JSONDecodeError:
        args = None
    if not isinstance(args, dict):
        return "RESULT: arguments unreadable."

    # One MIS call only: id_edit changes on every call, so ids from two
    # calls must never be mixed. Split into hits / others in Python.
    # rows = lookup({k: v for k, v in args.items() if k != "jenis_pekerjaan"})
    rows = lookup(args)
    if rows is None:
        return "RESULT: lookup failed."

    rows = [
    {**r, "jam_mulai": _hhmm(r.get("jam_mulai")), "jam_selesai": _hhmm(r.get("jam_selesai"))}
    for r in rows
    ]

    needle = str(args.get("jenis_pekerjaan") or "").strip().casefold()
    hits = [
        r for r in rows
        if needle in str(r.get("jenis_pekerjaan") or "").casefold()
    ]
    others = [r for r in rows if r not in hits]

    matched = hits[:TOP_ROWS]
    extra = others[: TOP_ROWS - len(matched)]

    if not matched and not extra:
        return "RESULT: 0 alokasi found."
    text = f"RESULT: {len(hits)} alokasi match the description: " + json.dumps(
        matched, ensure_ascii=False
    )
    if extra:
        text += (
            ". Other alokasi of the same owner, date, and project "
            "(may NOT match the description): "
            + json.dumps(extra, ensure_ascii=False)
        )
    return text


def _validate_calls(calls: list[dict[str, Any]]) -> dict[str, list[str]]:
    """FR-05: validation errors per tool-call id. Empty list = that row is safe."""
    return {
        tc.get("id", ""): validate_arguments(tc["function"].get("arguments", ""))
        for tc in calls
    }

def _project_problem(
    calls: list[dict[str, Any]], projects: Sequence[str]
) -> str | None:
    """Hard list check: every row's nama_proyek must exist in `projects`.

    Trim + case-insensitive match. Returns the user-facing question when some
    row's project is unknown, else None. Empty list means "no list to check
    against", so the check is skipped.
    """
    if not projects:
        return None
    canonical: dict[str, str] = {}
    for name in projects:
        canonical.setdefault(name.strip().casefold(), name)
    lines: list[str] = []
    for tc in calls:
        args = json.loads(tc["function"].get("arguments", ""))
        value = str(args.get("nama_proyek", "")).strip()
        if value.casefold() in canonical:
            continue
        candidates = difflib.get_close_matches(
            value, list(canonical.values()), n=3, cutoff=0.5
        )
        if len(candidates) == 1:
            lines.append(f'Maksud kamu "{candidates[0]}"?')
        elif candidates:
            lines.append(
                f'Proyek "{value}" tidak ada. Pilih: {", ".join(candidates)}'
            )
        else:
            lines.append(f'Proyek "{value}" tidak ada di daftar proyek.')
    return " ".join(lines) or None

def _employee_problem(
    calls: list[dict[str, Any]], employees: Sequence[str]
) -> str | None:
    """Hard list check: every row's nama_karyawan must exist in `employees`.

    Trim + case-insensitive match. Returns the user-facing question when some
    row's employee is unknown, else None. Empty list means "no list to check
    against", so the check is skipped.
    """
    if not employees:
        return None
    canonical: dict[str, str] = {}
    for name in employees:
        canonical.setdefault(name.strip().casefold(), name)
    lines: list[str] = []
    for tc in calls:
        args = json.loads(tc["function"].get("arguments", ""))
        value = str(args.get("nama_karyawan", "")).strip()
        if value.casefold() in canonical:
            continue
        candidates = difflib.get_close_matches(
            value, list(canonical.values()), n=3, cutoff=0.5
        )
        if len(candidates) == 1:
            lines.append(f'Maksud kamu "{candidates[0]}"?')
        elif candidates:
            lines.append(
                f'Karyawan "{value}" tidak ada. Pilih: {", ".join(candidates)}'
            )
        else:
            lines.append(f'Karyawan "{value}" tidak ada di daftar karyawan.')
    return " ".join(lines) or None


def _canonical_map(valid: Sequence[str]) -> dict[str, str]:
    """casefolded name -> exact list spelling (first spelling wins)."""
    canonical: dict[str, str] = {}
    for name in valid:
        canonical.setdefault(name.strip().casefold(), name)
    return canonical


def _missing_names(values: Sequence[str], valid: Sequence[str]) -> list[str]:
    """Values with no trim+case-insensitive match in `valid` (order kept)."""
    canonical = _canonical_map(valid)
    return [value for value in values if value.strip().casefold() not in canonical]


def _resolve_name(value: str, tool_name: str, valid: Sequence[str]) -> str:
    """Tool result for one find_* call: facts only, no instructions.

    What to do with each result (ask which one, ask to recheck) is decided
    by the system prompt, not by this text (FR-09).
    """
    kind = "project" if tool_name == "find_project" else "employee"
    if not valid:
        return f"RESULT: {kind} list unavailable."
    if not value:
        return 'RESULT: name unreadable. Call again with {"name": "..."}.'
    canonical = _canonical_map(valid)
    wanted = value.strip().casefold()
    if wanted in canonical:
        return f"RESULT: exact match: {canonical[wanted]}"

    # 0.5 (not 0.6): OPRS-style abbreviations must still surface candidates.
    close = difflib.get_close_matches(wanted, list(canonical), n=3, cutoff=0.5)
    if close:
        return (
            f'RESULT: no exact match for "{value}". '
            f'Candidates: {"; ".join(canonical[key] for key in close)}'
        )
    return f'RESULT: no match for "{value}".'


def _redirect_problems(
    calls: list[dict[str, Any]], employees: Sequence[str], projects: Sequence[str]
) -> dict[str, str]:
    """Per call id: the tool error that sends unresolved names back to find_*.

    Empty string for a call whose names are all in the lists. Runs only after
    FR-05 passed, so the arguments parse as a JSON object here.
    """
    problems: dict[str, str] = {}
    for tc in calls:
        args = json.loads(tc["function"].get("arguments", ""))
        lines: list[str] = []
        for value in _missing_names([str(args.get("nama_karyawan", ""))], employees):
            lines.append(
                f'Karyawan "{value}" belum dipastikan. Panggil find_employee '
                "untuk menyelesaikannya, lalu kirim ulang create_alokasi."
            )
        for value in _missing_names([str(args.get("nama_proyek", ""))], projects):
            lines.append(
                f'Proyek "{value}" belum dipastikan. Panggil find_project '
                "untuk menyelesaikannya, lalu kirim ulang create_alokasi."
            )
        problems[tc.get("id", "")] = " ".join(lines)
    return problems


def _missing_lists_message(
    employees: Sequence[str], projects: Sequence[str]
) -> str | None:
    """Fail-closed: an empty list means the names cannot be checked at all
    (the server fetch may have failed), so a call must not reach the ERP."""
    if employees and projects:
        return None
    if not employees and not projects:
        return "Daftar karyawan dan proyek tidak tersedia, coba lagi."
    if not employees:
        return "Daftar karyawan tidak tersedia, coba lagi."
    return "Daftar proyek tidak tersedia, coba lagi."


def _canonical_name(value: str, valid: Sequence[str]) -> str:
    """Exact list spelling for `value`, or `value` itself when nothing fits."""
    wanted = value.strip().casefold()
    for name in valid:
        if name.strip().casefold() == wanted:
            return name
    return value


def _canonicalize_row(
    raw: str, employees: Sequence[str], projects: Sequence[str]
) -> str:
    """Rewrite a checked row's names to the exact list spellings.

    Returns `raw` untouched when nothing changed, so an already-canonical
    row keeps the model's exact JSON string (PRD sample shape unchanged).
    """
    args = json.loads(raw)
    changed = False
    # Explicit null means "user did not provide it"; the backend contract is
    # an absent key, so drop those and emit the stripped JSON.
    for name in OPTIONAL_FIELDS:
        value = args.get(name)
        if name in args and (
            value is None or (isinstance(value, str) and not value.strip())
    ):
            del args[name]
            changed = True
    for field, valid in (("nama_karyawan", employees), ("nama_proyek", projects)):
        value = str(args.get(field, ""))
        canonical = _canonical_name(value, valid)
        if canonical != value:
            args[field] = canonical
            changed = True
    return raw if not changed else json.dumps(args, separators=(",", ":"))


def _confirmed_rows(history: Sequence[dict[str, Any]]) -> list[dict[str, str ]]:
    """Structured rows from the pending confirmation summary, or [].

    The last assistant turn is the summary the user is confirming; prompt's
    parse_summary turns its 'a | b | c | d | e' lines back into row dicts.
    [] means "nothing to compare against" (no summary, or one that will not
    parse), which turns the row guard off and keeps the old behaviour.
    """
    for turn in reversed(history):
        if turn.get("role") == "assistant":
            return parse_summary(turn.get("content"))
    return []


def _same_rows(calls: list[dict[str, Any]], confirmed: list[dict[str, str ]]) -> bool:
    """True when the model's calls are exactly the confirmed rows (any order).

    Null values count as absent: a call sending "keterangan": null matches a
    confirmation row without the key.
    FR-05 already rejected null on required fields, so dropping None for
    any key here only ever hits optionals.
    """
    emitted = [json.loads(tc["function"].get("arguments", "")) for tc in calls]
    return canonical(emitted) == canonical(confirmed)


def canonical(rows):
    # parse_summary strips a trailing "." from the last column, so
    # compare without it on both sides.
    cleaned = [
        {
            k: v.strip().rstrip(".").strip() if isinstance(v, str) else v
            for k, v in row.items()
            if v is not None
        }
        for row in rows
    ]
    return sorted(
        json.dumps(row, sort_keys=True, ensure_ascii=False) for row in cleaned
    )


def run(
    raw_message: str,
    *,
    user_name: str,
    employees: Sequence[str],
    projects: Sequence[str],
    history: list[dict[str, Any]] | None = None,
    user_id: str | None = None,
    id_divisi: str | None = None,
    now: datetime | None = None,
    complete: Any = None,
    lookup_alokasi: Any = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Send one user message to the LLM and return (envelope dict, new history).

    `complete` is an injectable function `(messages, tools) -> dict` so tests
    can pass a stub; by default it is llm.complete.

    Bounded round loop: find_* calls get match results, create_alokasi calls
    get FR-05 validation, one row-guard nudge, and up to 2 redirects back to
    find_* for unresolved names. MAX_ROUNDS total, refusal when exhausted.
    """
    complete = complete or default_complete
    system = build_system_prompt(
        now or datetime.now(timezone.utc), user_name, employees, projects, id_divisi=id_divisi
    )
    prior = list(history or [])
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system},
        *prior,
        {"role": "user", "content": raw_message},
    ]

    tools = to_openai_tools([
        CREATE_ALOKASI_TOOL,
        CHECK_PROJECT_TOOL,
        CHECK_EMPLOYEE_TOOL,
        FIND_EMPLOYEE_TOOL,
        FIND_PROJECT_TOOL,
        FIND_ALOKASI_TOOL,
        UPDATE_ALOKASI_TOOL
    ])
    confirmed = _confirmed_rows(prior)
    confirmed_update = _confirmed_update(prior)
    listed_ids = _listed_ids(prior)

    validation_retries = 0
    redirects = 0
    nudged = False
    ask_nudged = False
    refuse_reason = ""
    message: dict[str, Any] = {}
    calls: list[dict[str, Any]] = []

    for _ in range(MAX_ROUNDS):
        response = complete(messages, tools=tools)
        message = response["choices"][0]["message"]

        #++VVVVVV CEK INTENT PENGECEKAN PROYEK
        project_checks = _project_check_calls(message)

        if project_checks:
            # Untuk pertanyaan keberadaan proyek, jangan lanjut ke
            # validasi create_alokasi atau retry alokasi.
            tc = project_checks[0]
            arguments = tc["function"].get("arguments", "{}")

            envelope = {
                "success": True,
                "type": "function_call",
                "function_name": "check_project",
                "arguments": arguments,
                "raw_message": raw_message,
                "user_id": user_id,
                "reply": "",
            }

            history_content = message.get("content") or ""

            new_history = [
                *prior,
                {"role": "user", "content": raw_message},
                {"role": "assistant", "content": history_content},
            ]

            envelope["history"] = new_history
            return envelope, new_history
        #++VVVVVV AKHIR CEK INTENT PENGECEKAN PROYEK

        #++++++ CEK INTENT PENGECEKAN KARYAWAN
        employee_checks = _employee_check_calls(message)

        if employee_checks:
            # Pertanyaan karyawan tidak boleh masuk ke alur create_alokasi.
            tc = employee_checks[0]
            arguments = tc["function"].get("arguments", "{}")

            envelope = {
                "success": True,
                "type": "function_call",
                "function_name": "check_employee",
                "arguments": arguments,
                "raw_message": raw_message,
                "user_id": user_id,
                "reply": "",
            }

            history_content = message.get("content") or ""

            new_history = [
                *prior,
                {"role": "user", "content": raw_message},
                {"role": "assistant", "content": history_content},
            ]

            envelope["history"] = new_history
            return envelope, new_history
        #++++++ AKHIR CEK INTENT PENGECEKAN KARYAWAN

        finds = _find_calls(message)
        alokasi_finds = _find_alokasi_calls(message)
        if finds or alokasi_finds:
            # Every tool call id in this turn gets a reply: find_* carries the
            # match result, a create_alokasi riding along gets "OK" and is only
            # acted on if the model sends it again in a later round.
            results = {
                fid: _resolve_name(
                    name, tool, employees if tool == "find_employee" else projects
                )
                for fid, tool, name in finds
            }
            for tc in alokasi_finds:
                results[tc.get("id", "")] = _lookup_alokasi_result(
                    tc, lookup_alokasi
                )
            messages = messages + [
                {
                    "role": "assistant",
                    "content": message.get("content"),
                    "tool_calls": message.get("tool_calls"),
                },
                *[
                    {
                        "role": "tool",
                        "tool_call_id": tc.get("id", ""),
                        "content": results.get(tc.get("id", ""), "OK"),
                    }
                    for tc in message.get("tool_calls") or []
                ],
            ]
            continue

        updates = _update_calls(message)
        if updates:
            if len(updates) > 1:
                refuse_reason = (
                    "Hanya satu alokasi yang bisa diubah per permintaan. "
                    "Tidak ada data yang dikirim."
                )
                break
            tc = updates[0]
            arguments = tc["function"].get("arguments", "")
            errors = validate_update_arguments(arguments) or _update_guard_errors(
                arguments, confirmed_update, listed_ids
            )
            if errors:
                if validation_retries >= 1:
                    refuse_reason = (
                        "Data ubahan tidak valid setelah dicoba ulang: "
                        + "; ".join(errors)
                    )
                    break
                validation_retries += 1
                messages = messages + [
                    {
                        "role": "assistant",
                        "content": message.get("content"),
                        "tool_calls": message.get("tool_calls"),
                    },
                    *[
                        {
                            "role": "tool",
                            "tool_call_id": c.get("id", ""),
                            "content": "\n".join(errors)
                            if c.get("id", "") == tc.get("id", "")
                            else "OK",
                        }
                        for c in message.get("tool_calls") or []
                    ],
                ]
                continue
            envelope = {
                "success": True,
                "type": "function_call",
                "function_name": "update_alokasi",
                "arguments": arguments,
                "raw_message": raw_message,
                "user_id": user_id,
                "reply": message.get("content"),
            }
            history_content = message.get("content") or ""
            new_history = [
                *prior,
                {"role": "user", "content": raw_message},
                {"role": "assistant", "content": history_content},
            ]
            envelope["history"] = new_history
            return envelope, new_history

        calls = _alokasi_calls(message)
        errors_by_id = _validate_calls(calls)

        if any(errors_by_id.values()):
            # FR-05: retry once, handing the validation errors back to the model.
            if validation_retries >= 1:
                errors = [
                    error
                    for tc in calls
                    for error in errors_by_id.get(tc.get("id", ""), [])
                ]
                refuse_reason = (
                    "Data tidak valid setelah dicoba ulang: " + "; ".join(errors)
                )
                break
            validation_retries += 1
            messages = messages + [
                {
                    "role": "assistant",
                    "content": message.get("content"),
                    "tool_calls": message.get("tool_calls"),
                },
                *[
                    {
                        "role": "tool",
                        "tool_call_id": tc.get("id", ""),
                        "content": "\n".join(errors_by_id.get(tc.get("id", ""), []))
                        or "OK",
                    }
                    for tc in message.get("tool_calls") or []
                ],
            ]
            continue

        if not calls:
            if not ask_nudged and _asks_about_jam_selesai(message.get("content")):
                # One conditional reminder: the model re-reads its own question
                # and keeps it only if the user really wrote an end time.
                ask_nudged = True
                messages = messages + [
                    {"role": "assistant", "content": message.get("content")},
                    {"role": "user", "content": _ASK_NUDGE},
                ]
                continue
            break  # plain text reply (or only unknown tool names) -> text envelope

        if missing := _missing_lists_message(employees, projects):
            # Fail-closed: with no list to check against, nothing reaches the ERP.
            refuse_reason = missing
            break

        if confirmed and not _same_rows(calls, confirmed):
            # FR-08 row guard: nudge once with the confirmed rows, refuse after.
            if nudged:
                refuse_reason = (
                    f"Isi alokasi tidak sesuai konfirmasi ({len(calls)} panggilan vs "
                    f"{len(confirmed)} baris, atau nilainya berbeda). "
                    "Tidak ada data yang dikirim."
                )
                break
            nudged = True
            messages = messages + [
                {
                    "role": "assistant",
                    "content": message.get("content"),
                    "tool_calls": message.get("tool_calls"),
                },
                *[
                    {
                        "role": "tool",
                        "tool_call_id": tc.get("id", ""),
                        "content": "OK",
                    }
                    for tc in message.get("tool_calls") or []
                ],
                {
                    "role": "user",
                    "content": (
                        f"Konfirmasi tadi menampilkan {len(confirmed)} baris dengan "
                        f"isi berikut:\n"
                        f"{json.dumps(confirmed, ensure_ascii=False)}\n"
                        f"Tapi kamu mengirim {len(calls)} panggilan atau nilainya "
                        f"berbeda. Kirim ulang tepat {len(confirmed)} panggilan "
                        "create_alokasi, satu per baris, persis seperti di atas."
                    ),
                },
            ]
            continue

        problems = _redirect_problems(calls, employees, projects)
        if any(problems.values()):
            # Fail closed: unresolved names go back to the model as a redirect
            # to find_* instead of a user-facing question (max 2 rounds).
            if redirects >= 2:
                refuse_reason = (
                    "Nama belum dapat dipastikan setelah beberapa percobaan. "
                    "Tidak ada data yang dikirim."
                )
                break
            redirects += 1
            messages = messages + [
                {
                    "role": "assistant",
                    "content": message.get("content"),
                    "tool_calls": message.get("tool_calls"),
                },
                *[
                    {
                        "role": "tool",
                        "tool_call_id": tc.get("id", ""),
                        "content": problems.get(tc.get("id", ""), "") or "OK",
                    }
                    for tc in message.get("tool_calls") or []
                ],
            ]
            continue

        # Accept: one row keeps the model's object string (PRD sample shape
        # unchanged); several rows become a JSON array string (FR-08). Names
        # are rewritten to the exact list spellings first.
        #++VVVVVV DEBUG KATEGORI DARI AI
        for tc in calls:
            print(
                "AI CREATE ALOKASI RAW:",
                tc["function"].get("arguments"),
                flush=True
            )
        #//++VVVVVV
        rows = [
            _canonicalize_row(tc["function"]["arguments"], employees, projects)
            for tc in calls
        ]
        #++VVVVVV DEBUG ROW FINAL
        for row in rows:
            print("AI CREATE ALOKASI FINAL:", row, flush=True)
        #//++VVVVVV
        arguments = (
            rows[0] if len(rows) == 1 else json.dumps([json.loads(row) for row in rows])
        )
        envelope = {
            "success": True,
            "type": "function_call",
            "function_name": "create_alokasi",
            "arguments": arguments,
            "raw_message": raw_message,
            "user_id": user_id,
            "reply": message.get("content"),
        }
        history_content = message.get("content") or ""
        new_history = [
            *prior,
            {"role": "user", "content": raw_message},
            {"role": "assistant", "content": history_content},
        ]
        envelope["history"] = new_history
        return envelope, new_history
    else:
        # Loop used up MAX_ROUNDS without a decision (e.g. the model keeps
        # calling find_* without ever emitting create_alokasi).
        if not refuse_reason:
            refuse_reason = (
                "Percobaan terlalu banyak tanpa hasil. Tidak ada data yang dikirim."
            )

    if refuse_reason:
        envelope = {
            "success": False,
            "type": "error",
            "function_name": "",
            "arguments": "",
            "raw_message": raw_message,
            "user_id": user_id,
            "reply": refuse_reason,
        }
        history_content = refuse_reason
    else:

        reply = message.get("content") or ""

        if not reply.strip():
            reply = "Maaf, AI lokal/OpenAI sedang ada galat."


        envelope = {
            "success": True,
            "type": "text",
            "function_name": "",
            "arguments": "",
            "raw_message": raw_message,
            "user_id": user_id,
            "reply": reply,
        }
        # history_content = message.get("content") or ""
        history_content = reply

    new_history = [
        *prior,
        {"role": "user", "content": raw_message},
        {"role": "assistant", "content": history_content},
    ]
    # FR-16: the backend only sees the envelope, so the notepad rides along
    # in it; it stores the list and passes it back as history= next request.
    envelope["history"] = new_history
    return envelope, new_history
