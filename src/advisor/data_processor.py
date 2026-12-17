def process_project_health(response_data):

  if not isinstance(response_data, dict):
    return None
  
  project_data = response_data.get("data")

  if not isinstance(project_data, dict):
    return None
  
  duration = project_data.get("data_durasi_project")
  material = project_data.get("data_pemakaian_material_project")
  pressure = project_data.get("data_pressure_project")
  profit_loss = project_data.get("data_profit_loss_project")
  progress = project_data.get("data_progress_project")
  project_score = project_data.get("project_health_score")

  duration_details = duration.get("data_penentu") if isinstance(duration, dict) else None
  material_details = material.get("data_penentu") if isinstance(material, dict) else None
  pressure_details = pressure.get("data_penentu") if isinstance(pressure, dict) else None
  profit_loss_details = profit_loss.get("data_penentu") if isinstance(profit_loss, dict) else None

  # Validate data_penentu
  if not isinstance(duration_details, dict):
    duration_details = None

  if not isinstance(material_details, dict):
    material_details = None

  if not isinstance(pressure_details, dict):
    pressure_details = None

  if not isinstance(profit_loss_details, dict):
    profit_loss_details = None

  duration_result = duration.get("hasil_akhir") if isinstance(duration, dict) else None
  material_result = material.get("hasil_akhir") if isinstance(material, dict) else None
  pressure_result = pressure.get("hasil_akhir") if isinstance(pressure, dict) else None
  profit_loss_result = profit_loss.get("hasil_akhir") if isinstance(profit_loss, dict) else None
  progress_details = (progress[0].get("hasil_akhir") if isinstance(progress, list) 
                                                     and len(progress) > 0
                                                     and isinstance(progress[0], dict)
                                                     else None
                                                     )

  # Validate hasil_akhir
  if not isinstance(duration_result, dict):
    duration_result = None

  if not isinstance(material_result, dict):
    material_result = None

  if not isinstance(pressure_result, dict):
    pressure_result = None

  if not isinstance(profit_loss_result, dict):
    profit_loss_result = None

  # Validate project_score
  if not isinstance(project_score, dict):
    project_score = None

  processed_data = {
    "duration": duration_details,
    "duration_result": duration_result,
    "material": material_details,
    "material_result": material_result,
    "pressure": pressure_details,
    "pressure_result": pressure_result,
    "profit_loss": profit_loss_details,
    "profit_loss_result": profit_loss_result,
    "progress": progress_details,
    "project_score": project_score
  }

  return processed_data