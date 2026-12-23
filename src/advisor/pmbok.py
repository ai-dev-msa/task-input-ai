from pathlib import Path

def load_pmbok():
    text = Path(__file__).with_name("pmbok_summary.txt").read_text(encoding="utf-8")
    sections = {}

    for block in text.split("## ")[1:]:
        title, _, body = block.partition("\n")
        sections[title.strip()] = body.strip()

    return sections

PMBOK = load_pmbok()