"""Run the prototype in a terminal or inspect sources offline."""

from __future__ import annotations

import argparse
import json
import time
from collections import deque
from pathlib import Path

from assistant import Assistant
from model import Settings, warn
from retrieval import Query
from solution import run_batch


ROOT = Path(__file__).resolve().parent


def show_answer(answer, as_json=False):
    if as_json:
        print(json.dumps(answer.as_dict(), ensure_ascii=False, indent=2))
        return
    print(answer.text)
    sources = dict.fromkeys(s.excerpt.id for block in answer.blocks for s in block.sources)
    if sources:
        print("Фрагменты для команды source: " + ", ".join(sources))


def main():
    parser = argparse.ArgumentParser(description="Юридический ассистент ПСБ")
    parser.add_argument("--kb", type=Path, default=ROOT / "data" / "knowledge-base.zip")
    sub = parser.add_subparsers(dest="command", required=True)
    ask = sub.add_parser("ask", help="Получить обоснованный ответ через прокси")
    ask.add_argument("question")
    ask.add_argument("--json", action="store_true")
    sub.add_parser("chat", help="Вести диалог в терминале")
    search = sub.add_parser("search", help="Найти фрагменты офлайн")
    search.add_argument("question")
    search.add_argument("--limit", type=int, default=5)
    source = sub.add_parser("source", help="Открыть фрагмент или документ по ID")
    source.add_argument("id")
    batch = sub.add_parser("batch", help="Обработать CSV через прокси")
    batch.add_argument("questions", type=Path)
    batch.add_argument("--output", type=Path, default=Path("submission.csv"))
    args = parser.parse_args()

    settings = Settings.from_env()
    use_model = args.command in {"ask", "chat", "batch"}
    if use_model and not settings.configured:
        warn("Прокси не настроен. Для поддерживаемых тем будут даны ответы по прямым цитатам из базы.")
    if args.command == "batch":
        run_batch(args.questions, args.kb, args.output, settings)
        return
    assistant = Assistant(args.kb, settings, use_model=use_model)
    assistant.prepare(time.monotonic() + 50)
    if args.command == "ask":
        show_answer(assistant.answer(args.question, time.monotonic() + 105), args.json)
    elif args.command == "search":
        matches = assistant.search(args.question)[:max(1, args.limit)]
        if not matches:
            print("Совпадений в базе не найдено.")
        for item in matches:
            print(f"[{item.id}] {item.citation} · строки {item.start}–{item.end}\n{item.text}\n")
    elif args.command == "source":
        excerpt = assistant.index.by_id.get(args.id)
        if excerpt:
            print(f"{excerpt.citation} · {excerpt.document.path} · строки {excerpt.start}–{excerpt.end}\n{excerpt.text}")
            print(f"Полный документ: source {excerpt.document.id}")
            return
        document = next((d for d in assistant.documents if d.id == args.id), None)
        if not document:
            parser.error("ID фрагмента или документа не найден")
        print(document.title + "\n")
        for i, line in enumerate(document.lines, 1):
            print(f"{i:3}  {line}")
    else:
        print("Введите вопрос. /new начинает новый диалог. /exit завершает работу.")
        history = deque(maxlen=5)
        while True:
            try:
                question = input("\nВы: ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if question == "/exit":
                break
            if question == "/new":
                history.clear()
                continue
            if not question:
                continue
            user_history = "\n".join(turn[0] for turn in history)[-5000:]
            assistant_history = "\n".join(turn[1] for turn in history)[-3000:]
            answer = assistant.answer(Query(question[-10000:], user_history, assistant_history), time.monotonic() + 105)
            show_answer(answer)
            history.append((question, answer.text))


if __name__ == "__main__":
    main()
