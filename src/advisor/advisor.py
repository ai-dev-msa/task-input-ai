import json

from dotenv import load_dotenv
from alokasi_agent.llm import complete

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

  fake_findings = {
    "duration": {"status": "overdue", "overdue_days": 10},
    "material": {"status": "insufficient_data"}
  }

  print(ask_advisor(fake_findings))