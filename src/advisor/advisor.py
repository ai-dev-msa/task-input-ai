import json

from dotenv import load_dotenv
from alokasi_agent.llm import complete

from advisor.data_processor import process_project_health
from advisor.rules import evaluate_project

def ask_advisor(findings):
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

if __name__ == "__main__":
  load_dotenv()

  with open("advisor/sample.json") as file:
    raw = json.loa

  print(ask_advisor(fake_findings))