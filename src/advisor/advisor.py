import json

from alokasi_agent.llm import complete

from advisor.data_processor import process_project_health
from advisor.rules import evaluate_project

def generate_advice(findings):
  messages = [
    {
      "role": "system",
      "content": (
        "You are a project advisor. Use only the findings given"
        "Reply in 2-3 sentences"
      ),
    },
    {"role": "user", "content": json.dumps(findings)},
  ]
  response = complete(messages)
  return response["choices"][0]["message"]["content"]

def run_advisor(response_data):
  processed_data = process_project_health(response_data)
  if processed_data is None:
    return None
  findings = evaluate_project(processed_data)

  return generate_advice(findings)
