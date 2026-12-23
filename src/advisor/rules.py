from datetime import datetime

def get_project_context(processed_data):
  duration_data = processed_data.get("duration")

  if not isinstance(duration_data, dict):
    duration_data = {}

  return {
    "status_project": duration_data.get("status_project")
  }


def evaluate_duration(processed_data):
    duration_data = processed_data.get("duration")

    if not isinstance(duration_data, dict):
        return {
            "status": "insufficient_data",
            "finding": "Duration data is unavailable."
        }

    status_project = duration_data.get("status_project")
    keterlambatan = duration_data.get("keterlambatan_hari")
    start_date = duration_data.get("tanggal_start_aktual")
    deadline_value = duration_data.get("deadline")

    if not start_date or not deadline_value:
        return {
            "status": "insufficient_data",
            "finding": "Project start date or deadline is missing."
        }

    # Completed project
    if status_project == "close":
        if keterlambatan is None:
            return {
                "status": "insufficient_data",
                "finding": "Historical delay data is unavailable."
            }

        if keterlambatan > 0:
            return {
                "status": "historical_delay",
                "delay_days": keterlambatan
            }

        return {
            "status": "completed_on_time",
            "delay_days": 0
        }

    # Ongoing project
    ongoing_statuses = [
        "survey", "start", "commisioning", "reporting"
    ]

    if status_project in ongoing_statuses:
        try:
            deadline = datetime.strptime(
                deadline_value[:10], "%Y-%m-%d"
            ).date()
        except (ValueError, TypeError):
            return {
                "status": "insufficient_data",
                "finding": "Deadline format is invalid."
            }

        today = datetime.today().date()

        if today > deadline:
            return {
                "status": "overdue",
                "overdue_days": (today - deadline).days
            }

        return {
            "status": "within_deadline"
        }

    # Work completed, payment still pending
    payment_pending_statuses = [
        "bast", "pra-invoice", "invoice",
        "retensi", "invoice retensi"
    ]

    if status_project in payment_pending_statuses:
        return {
            "status": "work_completed_pending_payment",
            "delay_days": keterlambatan
        }

    # Other lifecycle statuses
    if status_project == "hold":
        return {"status": "on_hold"}

    if status_project == "batal":
        return {"status": "cancelled"}

    return {
        "status": "unknown_project_status",
        "finding": "Project lifecycle status is not recognized."
    }


def evaluate_progress(processed_data):
    progress_data = processed_data.get("progress")

    if not isinstance(progress_data, dict):
        return {
            "status": "insufficient_data",
            "finding": "Progress data is unavailable."
        }

    progress_value = progress_data.get("persentase")

    if progress_value is None:
        return {
            "status": "insufficient_data",
            "finding": "Project progress is not available."
        }

    try:
        progress = float(
            str(progress_value).replace("%", "").replace(",", ".").strip()
        )
    except (ValueError, TypeError):
        return {
            "status": "invalid_data",
            "finding": "Project progress is not a valid number."
        }

    if not 0 <= progress <= 100:
        return {
            "status": "invalid_data",
            "finding": "Project progress is outside the 0–100% range."
        }

    if progress == 100:
        return {
            "status": "completed",
            "progress": progress
        }

    if progress == 0:
        return {
            "status": "no_progress_recorded",
            "progress": progress
        }

    return {
        "status": "in_progress",
        "progress": progress
    }

def calculate_material_ratio(numerator, denominator):
    if denominator > 0:
        return (numerator / denominator) * 100

    if denominator == 0 and numerator > 0:
        return 100.0

    return None


def calculate_material_score(ratio):
    if ratio is None:
        return None

    if ratio <= 0:
        return 100
    elif ratio <= 2:
        return 90
    elif ratio <= 5:
        return 75
    elif ratio <= 10:
        return 50
    elif ratio <= 20:
        return 25
    else:
        return 0

def calculate_material_score_total(component_scores):
    weights = {
        "gr": 0.30,
        "reject": 0.30,
        "selisih": 0.40
    }

    active_scores = {
        name: score
        for name, score in component_scores.items()
        if score is not None
    }

    if not active_scores:
        return None

    active_weight = sum(
        weights[name] for name in active_scores
    )

    total_score = sum(
        active_scores[name] * weights[name]
        for name in active_scores
    )

    return total_score / active_weight

def calculate_weighted_material_score(material_score):
    if material_score is None:
        return None

    return (material_score / 100) * 20

def evaluate_material(processed_data):
    material_data = processed_data.get("material")

    if not isinstance(material_data, dict):
        return {
            "status": "insufficient_data",
            "finding": "Material data is unavailable"
        }

    totals = material_data.get("total_gi_gr_gireal_qc_reject_selisih")

    if not isinstance(totals, dict):
        return {
            "status": "insufficient_data",
            "finding": "Material total are unavailable."
        }

    required_fields = [
        "total_gi",
        "total_gi_real",
        "total_gr",
        "total_reject",
        "total_selisih"
    ]

    if any(totals.get(field) is None for field in required_fields):
        return {
            "status": "insufficient_data",
            "finding": "Some material totals are missing"
        }

    try:
        total_gi = float(totals["total_gi"])
        total_gi_real = float(totals["total_gi_real"])
        total_gr = float(totals["total_gr"])
        total_reject = float(totals["total_reject"])
        total_selisih = float(totals["total_selisih"])
    except (ValueError, TypeError):
        return {
            "status": "invalid_data",
            "finding": "Material totals contain invalid values"
        }

    values = [total_gi, total_gi_real, total_gr, total_reject, total_selisih]

    if any(value < 0 for value in values):
        return {
            "status": "invalid_data",
            "finding": "Material totals cannot be negative"
        }

    gr_ratio = calculate_material_ratio(total_gr, total_gi)
    reject_ratio = calculate_material_ratio(total_reject, total_gi_real)
    selisih_ratio = calculate_material_ratio(total_selisih, total_gi_real)

    gr_score = calculate_material_score(gr_ratio)
    reject_score = calculate_material_score(reject_ratio)
    selisih_score = calculate_material_score(selisih_ratio)

    component_scores = {
        "gr": gr_score,
        "reject": reject_score,
        "selisih": selisih_score
    }

    material_score = calculate_material_score_total(component_scores)

    if material_score is None:
        return {
            "status": "insufficient_data",
            "finding": "No material activity is recorded"
        }

    weighted_material_score = calculate_weighted_material_score(material_score)
    
    return {
        "status": "evaluated",
        "gr_ratio": gr_ratio,
        "reject_ratio": reject_ratio,
        "selisih_ratio": selisih_ratio,
        "gr_score": gr_score,
        "reject_score": reject_score,
        "selisih_score": selisih_score,
        "material_score": material_score,
        "weighted_material_score": weighted_material_score
    }

def is_high_load(jumlah_jenis_pekerjaan, jumlah_boq):
    return jumlah_jenis_pekerjaan > 3 and jumlah_boq > 5

def count_high_load(people):
    counter = 0

    for person in people:
        if is_high_load(person["jumlah_jenis_pekerjaan"], person["jumlah_boq"]):
            counter += 1
    return counter

def calculate_pressure_score(high_load_count, jumlah_manpower):
    if jumlah_manpower == 0:
        return None

    percentage = (high_load_count / jumlah_manpower) * 100
    final_percentage = 100 - percentage
    
    return final_percentage

def is_project_overloaded(high_load_count, jumlah_manpower):
    return jumlah_manpower > 3 and high_load_count >= 1 

def evaluate_pressure(processed_data):
    pressure_data = processed_data.get("pressure")

    if not isinstance(pressure_data, dict):
        return {
            "status": "insufficient_data",
            "finding": "Pressure data is unavailable."
        }

    jumlah_manpower = pressure_data.get("jumlah_manpower")
    people = pressure_data.get("detail_manpower")  

    if not jumlah_manpower or not people:
        return {
            "status": "insufficient_data",
            "finding": "No manpower is recorded."
        }

    high_load_count = count_high_load(people)
    pressure_score = calculate_pressure_score(high_load_count, jumlah_manpower)
    overloaded = is_project_overloaded(high_load_count, jumlah_manpower)

    return {
        "status": "evaluated",
        "high_load_count": high_load_count,
        "pressure_score": pressure_score,
        "is_overloaded": overloaded
    }

def calculate_invoicing_score(persentase_terlambat):
    if persentase_terlambat is None:
        return None
    score = 100 - persentase_terlambat

    return max(0, min(100, score))

def calculate_invoice_cap(jumlah_terlambat, maksimal_keterlambatan, overdue_3_bulan):
    if overdue_3_bulan > 0 or maksimal_keterlambatan > 90:
        return 49
    if jumlah_terlambat > 0:
        return 69
    return 100

def evaluate_invoicing(processed_data):
    profit_loss_data = processed_data.get("profit_loss")
    if not isinstance(profit_loss_data, dict):
        return {"status": "insufficient_data", "finding": "invoicing data is unavailable"}

    invoicing = profit_loss_data.get("invoicing_punctuality")
    if not isinstance(invoicing, dict) or not invoicing.get("jumlah_invoice"):
        return {"status": "insufficient_data", "finding": "No invoice is recorded"}

    persentase = invoicing.get("persentase_invoice_terlambat")
    jumlah_terlambat = invoicing.get("invoice_terlambat")
    maksimal = invoicing.get("maksimal_keterlambatan")
    overdue = invoicing.get("invoice_overdue_lebih_3_bulan")

    if persentase is None or jumlah_terlambat is None or maksimal is None or overdue is None:
        return {"status": "insufficient_data", "finding": "Insufficient data"}

    status = "late_invoice" if jumlah_terlambat > 0 else "on_time"
    score = calculate_invoicing_score(persentase)
    cap = calculate_invoice_cap(jumlah_terlambat, maksimal, overdue)

    return {
        "status": status,
        "jumlah_terlambat": jumlah_terlambat,
        "maksimal_keterlambatan": maksimal,
        "score": score,
        "cap": cap
    }

def calculate_profit_loss_score(persentase):
    if persentase is None:
        return None
    score = (persentase + 100) / 2

    return max(0, min(100, score))

def evaluate_profit_loss(processed_data):
    profit_loss_data = processed_data.get("profit_loss")

    if not isinstance (profit_loss_data , dict):
        return {"status": "insufficient_data", "finding": "Profit loss data is unavailable"}

    profit_loss = profit_loss_data.get("profit_loss")
    profit_loss_percentage = profit_loss_data.get("profit_loss_percentage")
    gross_profit = profit_loss_data.get("gross_profit")

    if profit_loss is None or profit_loss_percentage is None or gross_profit is None:
        return {"status": "insufficient_data", "finding": "Profit loss values are missing"}
    
    if profit_loss < 0:
        status = "loss"
    elif profit_loss == 0:
        status = "break_even"
    else:
        status = "profit"

    if gross_profit < 0:
        score = None
    else:
        score = calculate_profit_loss_score(profit_loss_percentage)

    return {
        "status": status,
        "profit_loss": profit_loss,
        "score": score
    }


def evaluate_project(processed_data):
    return {
        "context": get_project_context(processed_data),
        "duration": evaluate_duration(processed_data),
        "progress": evaluate_progress(processed_data),
        "material": evaluate_material(processed_data),
        "pressure": evaluate_pressure(processed_data),
        "invoicing": evaluate_invoicing(processed_data),
        "profit_loss": evaluate_profit_loss(processed_data)
    }