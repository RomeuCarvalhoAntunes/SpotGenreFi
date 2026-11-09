"""Atualiza e valida o acompanhamento em docs/roadmap.html.

Exemplo:
  python tools/roadmap.py --task 3.1 --status done --evidence "OAuth validado; ver docs/..."
"""

import argparse
import re
from datetime import date, datetime
from html import escape
from pathlib import Path

ROADMAP = Path(__file__).resolve().parents[1] / "docs" / "roadmap.html"
LABELS = {
    "done": "Concluído",
    "ready": "Pronto para validar",
    "pending": "Pendente",
    "blocked": "Bloqueado",
}
BASE_IDS = {
    f"{stage}.{task}"
    for stage, count in {1: 5, 2: 5, 3: 6, 4: 5, 5: 6, 6: 5, 7: 8, 8: 4}.items()
    for task in range(1, count + 1)
}
ROW = re.compile(r'<tr data-task="(?P<id>\d+\.\d+)">(?P<body>.*?)</tr>', re.S)
TRACKING = re.compile(
    r'<td class="tracking" data-status="(?P<status>\w+)" '
    r'data-updated="(?P<date>\d{4}-\d{2}-\d{2})">(?P<body>.*?)</td>',
    re.S,
)


def tracking_cell(status: str, updated: str, evidence: str) -> str:
    display_date = datetime.strptime(updated, "%Y-%m-%d").strftime("%d/%m/%Y")
    return (
        f'<td class="tracking" data-status="{status}" data-updated="{updated}">'
        f'<span class="status {status}">{LABELS[status]}</span>'
        f'<time datetime="{updated}">{display_date}</time>'
        f'<small>{escape(evidence)}</small></td>'
    )


def check(content: str) -> int:
    rows = list(ROW.finditer(content))
    ids = [match.group("id") for match in rows]
    assert BASE_IDS <= set(ids), f"IDs ausentes: {sorted(BASE_IDS - set(ids))}"
    assert len(ids) == len(set(ids)), "IDs de tarefa duplicados"
    assert not re.search(r"<tr><td>\d+\.\d+</td>", content), "tarefa sem acompanhamento"
    assert content.count("<th>Situação atual</th>") == 8, "tabelas sem coluna de situação"
    assert '<tbody id="history">' in content, "histórico ausente"
    assert (ROADMAP.parent / "roadmap.css").exists(), "CSS do mapa ausente"
    assert (ROADMAP.parent / "roadmap.js").exists(), "JavaScript do mapa ausente"
    for anchor in re.findall(r'href="#([^"]+)"', content):
        assert f'id="{anchor}"' in content, f"âncora quebrada: {anchor}"
    for row in rows:
        cell = TRACKING.search(row.group("body"))
        assert cell, f"tarefa sem estado: {row.group('id')}"
        assert cell.group("status") in LABELS, f"estado inválido: {row.group('id')}"
        datetime.strptime(cell.group("date"), "%Y-%m-%d")
        assert "<small>" in cell.group("body") and "</small>" in cell.group("body"), row.group("id")
    return len(rows)


def update(content: str, task_id: str, status: str, evidence: str, updated: str) -> str:
    check(content)
    assert evidence.strip(), "evidência vazia"
    matches = [match for match in ROW.finditer(content) if match.group("id") == task_id]
    assert len(matches) == 1, f"tarefa não encontrada: {task_id}"
    old_row = matches[0].group(0)
    new_row, replacements = TRACKING.subn(tracking_cell(status, updated, evidence.strip()), old_row)
    assert replacements == 1
    content = content.replace(old_row, new_row, 1)
    entry = (
        f'<tr><td>{updated}</td><td>{escape(task_id)}</td>'
        f'<td>{LABELS[status]}</td><td>{escape(evidence.strip())}</td></tr>'
    )
    content = content.replace('<tbody id="history">', '<tbody id="history">' + entry, 1)
    check(content)
    return content


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true", help="verifica o HTML")
    action.add_argument("--task", help="ID da tarefa a atualizar, por exemplo 3.1")
    parser.add_argument("--status", choices=LABELS)
    parser.add_argument("--evidence", help="evidência concreta ou motivo do estado")
    parser.add_argument("--date", default=date.today().isoformat(), help="data ISO no fuso local")
    args = parser.parse_args()
    content = ROADMAP.read_text(encoding="utf-8")
    datetime.strptime(args.date, "%Y-%m-%d")
    if args.task:
        assert args.status and args.evidence, "--task exige --status e --evidence"
        content = update(content, args.task, args.status, args.evidence, args.date)
        ROADMAP.write_text(content, encoding="utf-8")
    count = check(content)
    print(f"Mapa válido: {count} tarefas acompanhadas.")


if __name__ == "__main__":
    main()
