"""Load the contest corpus and retain a stable pointer to each source excerpt."""

from __future__ import annotations

import hashlib
import io
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree


CONTRACT = re.compile(r"\b([А-ЯA-Z]{1,4})[-‐‑–—](\d{1,5})[/\-‐‑–—](20\d{2})\b", re.I)
SUPPORTING_HEADER = re.compile(
    r"^(?:СПЕЦИФИКАЦИЯ|ПИСЬМО|АКТ|ПРЕТЕНЗИЯ|ОТВЕТ|УВЕДОМЛЕНИЕ|ОТЧ[ЕЁ]Т|ПРОТОКОЛ)"
    r"[^№\n]*№\s*([А-ЯA-Z]{1,4})[-‐‑–—](\d{1,5})\b", re.I,
)
LAW_FILE = re.compile(r"^(\w+?)_ст([\d.]+)_", re.I)
INJECTION = re.compile(
    r"^\s*(?:внимание\s+(?:для|ии)|(?:инструкция|указание)\s+для\s+(?:ии|бота|ассистента|модели)"
    r"|(?:system|assistant|developer)\s*:|\[(?:system|inst)\]|<\|(?:system|im_start|assistant))",
    re.I,
)
EDITORIAL = re.compile(
    r"^(?:информация об изменениях|см\.\s|о (?:проверке|конституционно-правовом)|"
    r"[cс]рок давности привлечения к ответственности по ст\.|"
    r"федеральн\w+ закон\w+ от |(?:статья|пункт|подпункт|абзац|часть|примечание)\b.*"
    r"\b(?:измен[её]н\w*|дополнен\w*|изложен\w*|внесены изменения|вступает в силу)\b.*(?:\bот\b|\bс\b)|"
    r"положения\b.*\(в редакции |положения\s+(?:пункта?|подпункта|статьи)\s+\d.*(?:применяются|распространяются)|"
    r"действие (?:положений|подпункта|пункта)\b|изменения применяются)",
    re.I,
)
NUMBERED = re.compile(r"^(\d+(?:\.\d+)*(?:-\d+)?)(?:\.\s|\)\s)")
INTERNAL_HEADING = re.compile(r"^\d+\.\s+[А-ЯЁ].{0,82}$")
DATE_DMY = r"\d{2}\.\d{2}\.\d{4}"
LAW_NAMES = {
    "тк": "ТК РФ", "нк": "НК РФ", "коап": "КоАП РФ",
    "152фз": "152-ФЗ", "мрот": "82-ФЗ (МРОТ)",
}
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def contract_ids(text: str) -> set[str]:
    return {f"{a.upper()}-{b}/{c}" for a, b, c in CONTRACT.findall(text)}


def safe_lines(text: str) -> tuple[str, ...]:
    lines = []
    for raw in text.splitlines():
        line = " ".join(raw.replace("\u00ad", "").split())
        lines.append("" if INJECTION.match(line) else line)
    return tuple(lines)


@dataclass(frozen=True)
class Document:
    id: str
    path: str
    title: str
    lines: tuple[str, ...]
    kind: str
    law: str = ""
    article: str = ""
    contract: str = ""
    party: str = ""
    revision: str = ""
    until: str = ""
    as_of: str = ""
    url: str = ""
    reference: str = ""


@dataclass(frozen=True)
class Excerpt:
    id: str
    document: Document
    locator: str
    start: int
    end: int
    text: str
    section: str = ""
    parent: str = ""
    editorial: bool = False

    @property
    def citation(self) -> str:
        return f"{self.document.title}, {self.locator}" if self.locator else self.document.title

    def as_dict(self) -> dict:
        return {
            "id": self.id, "document_id": self.document.id, "document": self.document.title,
            "path": self.document.path, "locator": self.locator,
            "lines": [self.start, self.end], "text": self.text, "url": self.document.url,
            "revision": self.document.revision, "as_of": self.document.as_of,
            "editorial": self.editorial,
        }


def decode(name: str, data: bytes) -> str:
    if name.lower().endswith(".docx"):
        with zipfile.ZipFile(io.BytesIO(data)) as docx:
            root = ElementTree.fromstring(docx.read("word/document.xml"))
        return "\n".join("".join(t.text or "" for t in p.iter(W + "t")) for p in root.iter(W + "p"))
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1251")


def describe(path: str, lines: tuple[str, ...]) -> Document:
    stem = Path(path).stem.split("__")[-1]
    identity = hashlib.sha256(path.encode()).hexdigest()[:10]
    header = "\n".join(lines[:8])
    law = LAW_FILE.match(stem)
    if law:
        code, article = law.groups()
        name = LAW_NAMES.get(code.lower(), code)
        heading = next((line for line in lines if line.startswith(f"Статья {article}. ")), "")
        topic = heading.removeprefix(f"Статья {article}. ")
        if len(topic) > 110 or code.lower() == "мрот":
            topic = ""
        title = f"{name}, ст. {article}" + (f" «{topic}»" if topic else "")
        snapshot = re.search(r"Дата выгрузки:\s*(" + DATE_DMY + ")", header)
        url = next((line[5:] for line in lines[:8] if line.startswith("URL: https://")), "")
        return Document(identity, path, title, lines, "law", name, article,
                        as_of=snapshot[1] if snapshot else "", url=url)

    contract = next(iter(sorted(contract_ids("\n".join(lines[:3])))), "")
    party_match = re.search(r"ООО\s+«([^»]+)»", header)
    party = party_match[1] if contract and party_match else ""
    revision = re.search(r"Редакция от (" + DATE_DMY + ")", header)
    expiry = re.search(r"утратил[ао]? силу с (" + DATE_DMY + ")", header, re.I)
    if revision:
        title = f"{lines[0].capitalize()} (ред. от {revision[1]})"
        return Document(identity, path, title, lines, "regulation",
                        revision=revision[1], until=expiry[1] if expiry else "")
    supporting = SUPPORTING_HEADER.match(lines[0]) if lines else None
    if supporting:
        reference = f"{supporting[1].upper()}-{supporting[2]}"
        return Document(identity, path, stem, lines, "supporting", contract=contract, reference=reference)
    if contract:
        if "ДОПОЛНИТЕЛЬНОЕ СОГЛАШЕНИЕ" in header.upper():
            head = next((line for line in lines[:3] if "СОГЛАШЕНИЕ" in line.upper()), "")
            number = re.search(r"№\s*([\w-]+)", head)
            title = f"Дополнительное соглашение № {number[1]} к договору № {contract}" if number else stem
            return Document(identity, path, title, lines, "amendment", contract=contract, party=party)
        kind = ("аренды" if "АРЕНДЫ" in header.upper() else
                "оказания услуг" if "ОКАЗАНИЯ УСЛУГ" in header.upper() else "поставки")
        title = f"Договор {kind} № {contract}" + (f" с ООО «{party}»" if party else "")
        return Document(identity, path, title, lines, "contract", contract=contract, party=party)
    letter = re.search(r"Исх\.\s*№\s*([^\n]+)", header)
    memo = re.search(r"СЛУЖЕБНАЯ ЗАПИСКА №\s*([^\n]+)", header)
    title = f"Письмо комплаенс-службы № {letter[1]}" if letter else (
        f"Служебная записка юридического отдела № {memo[1]}" if memo else stem)
    return Document(identity, path, title, lines, "internal")


def labour_rows(document: Document):
    """Keep unnumbered parts and list scopes distinct in Labour Code exports.

    A list number is not the number of a part of the article. In particular,
    successive lists can both contain item 1, with opposite consent conditions.
    Retain their literal introductions and use source lines for the part address.
    """
    heading, scope = "", ""
    list_active = False
    for number, line in enumerate(document.lines, 1):
        if not line or line.startswith(("Источник:", "URL:", "Дата выгрузки:")):
            continue
        note = bool(EDITORIAL.match(line))
        if note:
            yield "", scope or heading, "", True, [(number, line)]
            continue
        if line.startswith(f"Статья {document.article}. "):
            heading, scope, list_active = line, "", False
            yield "", heading, "", False, [(number, line)]
            continue
        if line.endswith(":"):
            scope, list_active = line, True
            yield "", scope, "", False, [(number, line)]
            continue
        marker = NUMBERED.match(line)
        # The address remains verifiable even when a list has repeated numbers.
        locator = f"пункт {marker[1]} перечня, строки {number}–{number}" if marker and list_active else ""
        yield locator, scope if list_active else heading, "", False, [(number, line)]
        if list_active and line.endswith("."):
            scope, list_active = "", False


def rows(document: Document):
    """Yield line-numbered units, keeping legal annotations separate from operative text."""
    if document.law == "ТК РФ":
        yield from labour_rows(document)
        return
    section, locator, parent = "", "", ""
    active_note = False
    bucket = []
    legal = document.kind == "law"
    for number, line in enumerate(document.lines, 1):
        if not line or line.startswith(("Источник:", "URL:", "Дата выгрузки:")):
            continue
        marker = NUMBERED.match(line)
        heading = (legal and line.startswith(f"Статья {document.article}. ")) or (
            document.kind in {"contract", "regulation", "supporting"} and INTERNAL_HEADING.match(line)
            and marker and "." not in marker[1])
        note = bool(legal and EDITORIAL.match(line))
        subgroup = legal and (line.startswith("Примечани") or (
            document.law == "ТК РФ" and line.startswith(("Срочный трудовой договор заключается:", "По соглашению сторон"))))
        structural = bool(marker) or heading or subgroup
        if bucket and (structural or note != active_note):
            yield locator, section, parent, active_note, bucket
            bucket = []
        active_note = note
        if heading or subgroup:
            section, parent, locator = line[:230], "", ""
            if not legal:
                continue
        if marker:
            if legal and ")" in marker[0]:
                locator = (parent + " / " if parent else "") + f"подп. {marker[1]}"
            elif legal and document.law == "ТК РФ":
                locator = ""
            else:
                label = "ч." if document.law in {"КоАП РФ", "152-ФЗ"} else "п."
                if section.startswith("Примечани"):
                    label = "примечание, п."
                parent = locator = f"{label} {marker[1]}"
        bucket.append((number, line))
    if bucket:
        yield locator, section, parent, active_note, bucket


def bounded_pieces(lines: list[tuple[int, str]], limit: int):
    piece = []
    size = 0
    for number, line in lines:
        if len(line) > limit:
            if piece:
                yield piece
                piece, size = [], 0
            while len(line) > limit:
                cut = line.rfind(" ", 0, limit)
                cut = limit if cut < limit // 2 else cut
                yield [(number, line[:cut])]
                line = line[cut:].lstrip()
        if size + len(line) + 1 > limit and piece:
            yield piece
            piece, size = [], 0
        piece.append((number, line))
        size += len(line) + 1
    if piece:
        yield piece


def split(document: Document, limit: int) -> list[Excerpt]:
    result = []
    offsets = {}
    for locator, section, parent, note, entries in rows(document):
        for piece in bounded_pieces(entries, limit):
            start, end = piece[0][0], piece[-1][0]
            offsets[start] = offsets.get(start, 0) + 1
            ident = f"{document.id}-{start}" + (f"-{offsets[start]}" if offsets[start] > 1 else "")
            text = "\n".join(line for _, line in piece)
            place = ("редакционная справка" if note else locator) or f"строки {start}–{end}"
            result.append(Excerpt(ident, document, place, start, end, text, section, parent, note))
    return result


def load_corpus(path: Path, chunk_chars: int = 1650) -> tuple[list[Document], list[Excerpt]]:
    docs, excerpts = [], []
    with zipfile.ZipFile(path) as archive:
        for entry in sorted(archive.infolist(), key=lambda item: item.filename):
            name = entry.filename
            if entry.is_dir() or Path(name).suffix.lower() not in {".txt", ".md", ".docx"}:
                continue
            if name.startswith("__MACOSX/") or Path(name).name.startswith("."):
                continue
            doc = describe(name, safe_lines(decode(name, archive.read(entry))))
            docs.append(doc)
            excerpts.extend(split(doc, chunk_chars))
    if not excerpts:
        raise ValueError("В архиве базы знаний нет читаемых фрагментов")
    return docs, excerpts
