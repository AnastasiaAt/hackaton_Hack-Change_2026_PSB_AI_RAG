"""Judge entry point. Read DATA_DIR and produce submission.csv in the working directory."""

from __future__ import annotations

import csv
import os
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from pathlib import Path

from assistant import Answer, Assistant, EMPTY, TECHNICAL
from chat_policy import chat_reply
from dialogue import Query as Dialogue
from model import Settings, env, integer, warn


def answer_row(assistant, raw: str, deadline: float):
    if not raw.strip():
        return Answer("clarify", message=EMPTY, method="extractive")
    dialogue = Dialogue.parse(raw)
    messages = [
        {"role": turn.role, "content": turn.content}
        for turn in dialogue.ordered_turns
        if turn.role in {"user", "assistant"} and turn.content.strip()
    ]
    if not messages or messages[-1]["role"] != "user":
        messages = [{"role": "user", "content": raw}]
    return chat_reply(assistant, messages, deadline)


def find_input(root: Path, *names: str) -> Path:
    for folder in dict.fromkeys((root, Path.cwd(), Path(__file__).resolve().parent / root)):
        for name in names:
            candidate = folder / name
            if candidate.is_file():
                return candidate
    raise FileNotFoundError(f"Не найден входной файл: {', '.join(names)}")


def read_questions(path: Path) -> list[tuple[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        if not reader.fieldnames or not {"id", "question"}.issubset(reader.fieldnames):
            raise ValueError("В questions.csv нужны колонки id и question")
        result, seen = [], set()
        for row in reader:
            ident, question = row["id"], row["question"]
            if ident is None or not ident.strip() or ident in seen or question is None:
                raise ValueError("Пустой или повторяющийся ID либо неполная строка")
            seen.add(ident)
            result.append((ident, question))
        return result


def write_output(path: Path, questions: list[tuple[str, str]], answers: list[str]):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=path.parent,
                                     prefix="submission-", suffix=".tmp", delete=False) as file:
        temp = Path(file.name)
        try:
            writer = csv.writer(file, quoting=csv.QUOTE_ALL, lineterminator="\n")
            writer.writerow(("id", "answer"))
            for (ident, _), text in zip(questions, answers):
                writer.writerow((ident, text))
        except BaseException:
            file.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def run_batch(questions_path: Path, archive: Path, output: Path, settings: Settings,
              time_budget: int = 1080) -> dict[str, int]:
    deadline = time.monotonic() + time_budget
    questions = read_questions(questions_path)
    answers = [TECHNICAL] * len(questions)
    write_output(output, questions, answers)
    if not questions:
        return {}
    if not settings.configured:
        warn("Прокси не настроен. Для поддерживаемых тем используются ответы по прямым цитатам.")

    assistant = Assistant(archive, settings)
    print(f"Вопросы: {len(questions)}. Документы: {len(assistant.documents)}. "
          f"Фрагменты: {len(assistant.excerpts)}. Потоки: {settings.workers}.", flush=True)
    assistant.prepare(deadline)
    completed = 0
    counts = {}
    methods = {}
    last_checkpoint = time.monotonic()

    def ask(question: str, row_budget: float):
        return answer_row(assistant, question, min(deadline, time.monotonic() + row_budget))

    def collect(future, row):
        nonlocal completed, last_checkpoint
        try:
            answer = future.result()
            answers[row] = answer.message if answer.status == "refusal" and answer.message and not answer.blocks else answer.text
            counts[answer.status] = counts.get(answer.status, 0) + 1
            methods[answer.method] = methods.get(answer.method, 0) + 1
        except Exception as exc:
            warn(f"Ошибка обработки строки {row + 1}: {type(exc).__name__}.")
            counts["technical"] = counts.get("technical", 0) + 1
        completed += 1
        if completed % 10 == 0 or time.monotonic() - last_checkpoint >= 15:
            write_output(output, questions, answers)
            last_checkpoint = time.monotonic()
            print(f"Обработано {completed}/{len(questions)}.", flush=True)

    with ThreadPoolExecutor(max_workers=settings.workers) as pool:
        jobs = {}
        next_row = 0
        try:
            while next_row < len(questions) or jobs:
                for future in tuple(jobs):
                    if future.done():
                        collect(future, jobs.pop(future))
                if next_row == len(questions) and not jobs:
                    break
                remaining = deadline - time.monotonic()
                if remaining < 0.5:
                    for future in jobs:
                        future.cancel()
                    warn("Исчерпан бюджет обработки. Для оставшихся ID сохранён технический ответ.")
                    break
                # Recalculate a fair share after each result; never let early rows consume the entire run.
                row_budget = min(105, max(2, remaining * settings.workers / max(1, len(questions) - completed)))
                while next_row < len(questions) and len(jobs) < settings.workers:
                    jobs[pool.submit(ask, questions[next_row][1], row_budget)] = next_row
                    next_row += 1
                done, _ = wait(jobs, timeout=min(1, remaining), return_when=FIRST_COMPLETED)
                for future in done:
                    collect(future, jobs.pop(future))
        finally:
            write_output(output, questions, answers)
    if completed < len(questions):
        counts["technical"] = counts.get("technical", 0) + len(questions) - completed
    print(f"Создан {output.name}. Ответов: {len(answers)}. Статусы: {counts}.", flush=True)
    print(f"Способы ответа: {methods}. API: {dict(assistant.proxy.metrics) if assistant.proxy else {}}.", flush=True)
    return counts


def main():
    root = Path(env("DATA_DIR", default="data"))
    run_batch(
        find_input(root, "questions.csv"),
        find_input(root, "knowledge-base.zip", "kb.zip", "knowledge_base.zip"),
        Path("submission.csv"),
        Settings.from_env(),
        integer("RAG_TIME_BUDGET", 1080, 2, 1120),
    )


if __name__ == "__main__":
    main()
