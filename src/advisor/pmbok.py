from pathlib import Path

def load_pmbok():
    text = Path(__file__).with_name("pmbok_summary.txt").read_text(encoding="utf-8")
    sections = {}

    for block in text.split("## ")[1:]:
        title, _, body = block.partition("\n")
        sections[title.strip()] = body.strip()

    return sections

PMBOK = load_pmbok()

def pick_sections(findings):
    domains = []
    status = {name: part.get("status") for name, part in findings.items()}

    late = (status["duration"] in ["overdue", "historical_delay"]
            or (findings["duration"].get("delay_days") or 0) > 0)
    if late:
        domains += ["Schedule", "Governance"]
    if status["duration"] == "overdue":
        domains.append("Risk")

    if status["progress"] == "no_progress_recorded" or (late and status["progress"] == "in_progress"):
        domains.append("Scope")

    material_score = findings["material"].get("material_score")
    if material_score is not None and material_score < 100:
        domains.append("Resources")
    if findings["pressure"].get("is_overloaded"):
        domains.append("Resources")

    if status["invoicing"] == "late_invoice":
        domains += ["Finance", "Stakeholder"]
    if status["profit_loss"] == "loss":
        domains.append("Finance")

    if "insufficient_data" in status.values():
        domains.append("Governance")

    # dict.fromkeys removes duplicates and keeps the order
    return {name: PMBOK[name] for name in dict.fromkeys(domains)}

if __name__ == "__main__":
    sample = {
        "duration": {"status": "overdue"},
        "progress": {"status": "in_progress"},
        "material": {"status": "insufficient_data"},
        "pressure": {"status": "evaluated", "is_overloaded": True},
        "invoicing": {"status": "late_invoice"},
        "profit_loss": {"status": "profit"},
    }
    picked = pick_sections(sample)
    print("Picked:", list(picked.keys()))
    print("Characters sent:", sum(len(text) for text in picked.values()))