"""Rank legal excerpts with BM25, document identifiers and optional semantic search."""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from functools import lru_cache

from corpus import CONTRACT, Excerpt, contract_ids


ROLE = re.compile(
    r"^\s*(?:\*\*|\[)?(пользователь|клиент|user|ассистент|assistant|бот|system|система|developer)"
    r"(?:\*\*|\])?\s*[:：]\s*(?:\*\*)?", re.I | re.M,
)
WORD = re.compile(r"[a-zа-я0-9]+(?:[.]\d+)*")
STOP = set("""
а без бы быть в вам вас весь во вот вы где да для до его ее её если есть за зачем и из или им их к как
какая какие какой когда кто ли мне может можно мы на надо нам нас наш не нет ни но нужно о об он она
они от по под после почему при про с сам свое свою сколько со так такая также там те тем то того тоже
только том тут у уже чем что чтобы эта эти это этом этот я ваш перед через
""".split())
SUFFIX = re.compile(
    r"(?:иями|ями|ами|ого|ему|ому|ыми|ими|ую|юю|ая|яя|ое|ее|ие|ые|ой|ей|ий|ый|"
    r"ов|ев|ам|ям|ах|ях|ых|их|ою|ею|ом|ем|ым|им|ии|ию|ью|ия|ья|иям|ась|лся|лась|лись|ется|ются|атся|"
    r"овать|ивать|ывать|ить|ать|ять|еть|уть|ение|ания|а|я|у|ю|е|о|ы|и|ь)$",
)
MONTHS = ("январ", "феврал", "март", "апрел", "ма", "июн", "июл", "август", "сентябр",
          "октябр", "ноябр", "декабр")
MONTH = "|".join(x + (r"[яйею]" if x == "ма" else r"[а-я]*") for x in MONTHS)
DATE = re.compile(
    rf"(?<![\d/])(?:(?P<dmy>\d{{1,2}}[./]\d{{1,2}}[./]20\d{{2}})"
    rf"|(?P<iso>20\d{{2}}-\d{{2}}-\d{{2}})|(?:(?:(?P<day>\d{{1,2}})\s+)?"
    rf"(?P<month>{MONTH})\s+)?(?P<year>20\d{{2}})(?![\d/]))",
)

PAYMENT = re.compile(
    r"срок\w*\s+оплат|оплат.*срок|(?:когда|через сколько|за сколько|в какой срок).*?(?:плат|перечисл)|срок.*платеж"
)

# Synonyms expand search terms only. Legal rules and numbers are read from the corpus.
ALIASES = (
    (r"арендн.*плат|плат.*за склад", "арендная плата вносится"),
    (r"съезжа|сда(ть|ем).*ключ|возвра\w*\s+(?:помещен|склад)", "возвращает помещение акту износ прекращение"),
    (r"электричеств|коммунальн\w+ (?:расход|услуг)", "коммунальные платежи электроэнергия отдельно счетам"),
    (r"(?:где|кто|какой суд|куда)[^.!?]{0,60}(?:спор|иск)|судебн\w+ спор", "споры передаются рассмотрение арбитражного суда"),
    (r"грузови|ворот|пропуска|въез|ноч[ьи]", "круглосуточный беспрепятственный доступ транспорта"),
    (r"дефект|брак|недостатк", "выявленные недостатки претензия акт качество"),
    (r"провер.*качеств|при[её]мк", "приемка количество качество поставки"),
    (r"аванс|предоплат", "предоплата соглашению сторон расчетов счет"),
    (PAYMENT.pattern, "оплата оплачивает расчеты календарных дней"),
    (r"куда.*достав|адрес.*постав|адрес.*достав|привезти|привезут", "доставляется доставку адресу склад спецификации"),
    (r"срок.*испытан|испытательн|главн.*бухгалтер.*испыт|главбух", "испытание приеме трудового договора главных бухгалтеров"),
    (r"переработ|сверхуроч", "сверхурочная работа привлечение продолжительность оплата"),
    (r"ндфл", "налог доходы физических лиц налоговая база"),
    (r"\b(?:ит|it)[-\s]|информационн\w* технолог", "информационные технологии разработка программ государственная аккредитация"),
    (r"ндс", "налог добавленную стоимость налогообложение ставка освобождение"),
    (r"мрот|минималк", "минимальный размер оплаты труда"),
    (r"иностран|санкци|валютн.*контрол", "иностранными контрагентами санкционная проверка валютный контроль"),
    (r"гендир|генеральн.*директор|одобр", "одобрению генеральным директором до подписания"),
    (r"согласов.*договор|договор.*согласов", "порядок согласования проект юридический бухгалтер финансовый директор"),
    (r"запуст.*согласован|инициатор", "инициатором согласования руководитель подразделения"),
    (r"переда.*оригинал|оригинал.*отнести|оригинал.*переда|хран.*оригинал",
     "подписанный оригинал договора передается юридический отдел хранения"),
    (r"взять.*оригинал|выдач.*оригинал|из архива", "выдача оригиналов архива заявке сэд"),
    (r"отозва|отзыв.*согласи", "отозвано отзыв согласия продолжить обработку персональных данных"),
    (r"летом|сезонн", "срочный трудовой договор сезонных работ природных условий"),
    (r"уменьш.*штраф|смягчающ|отягчающ|повторн.*налог", "ответственность налоговое правонарушение штраф обстоятельства"),
)

LAW_TOPICS = (
    (r"\bндс\b|добавленн\w*\s+стоимост", "нк", "164"),
    (r"освобожд.*ндс|ндс.*освобожд|\bусн\b.*ндс|ндс.*\bусн\b", "нк", "145"),
    (r"\bндфл\b|налог.*доход.*физическ", "нк", "224"),
    (r"налог\w*\s+на\s+прибыл", "нк", "284"),
    (r"смягчающ|отягчающ|повторн.*налогов.*правонаруш", "нк", "112"),
    (r"уменьш\w*.*штраф|штраф.*смягчающ|штраф.*отягчающ|штраф.*налогов.*правонаруш", "нк", "114"),
    (r"\bмрот\b|минималк|минимальн\w+ (?:размер оплат|оплат\w* труд)", "82фз", "1"),
    (r"переработ|сверхуроч", "тк", "99"),
    (r"(?:оплат|компенсац).*?(?:переработ|сверхуроч)|(?:переработ|сверхуроч).*?(?:оплат|компенсац)", "тк", "152"),
    (r"испытани|испытательн|главбух", "тк", "70"),
    (r"срочн\w* трудов|сезонн\w* работ", "тк", "59"),
    (r"отозва|согласи.*(?:персональн|обработк)|(?:персональн|обработк).*согласи", "152фз", "9"),
    (r"(?:штраф|ответственност).*персональн|персональн.*(?:штраф|ответственност|утечк)|утечк.*данн", "коап", "13.11"),
)
FOREIGN = re.compile(r"иностран|санкци|валютн\w+\s+контрол")
APPROVAL = re.compile(r"согласов|одобр|гендир|генеральн\w* директор")
FOREIGN_PROCEDURE = re.compile(r"провер|подпис|комплаенс|процедур")
SEPARATE_PENALTIES = re.compile(r"поглощ|складыва|за каждое|в сумме|только больш")
REPEATED_TAX_OFFENCE = re.compile(r"(?:аналогичн|повторн).{0,35}(?:налогов\w+\s+)?(?:право)?нарушен")


def normalize(value: str) -> str:
    return value.casefold().replace("ё", "е").translate(str.maketrans("‐‑–—", "----"))


@lru_cache(maxsize=28000)
def stem(word: str) -> str:
    if len(word) < 5 or not re.fullmatch("[а-я]+", word):
        return word
    short = SUFFIX.sub("", word)
    return short if len(short) >= 4 else word


def words(value: str) -> list[str]:
    return [stem(word) for word in WORD.findall(normalize(value))
            if word not in STOP and (len(word) > 2 or word.isdigit() or word in {"тк", "нк", "фз", "пд"})]


@dataclass(frozen=True)
class Query:
    question: str
    user_history: str
    assistant_history: str

    @classmethod
    def parse(cls, raw: str) -> Query:
        marks = list(ROLE.finditer(raw))
        users, assistants = [], []
        for i, match in enumerate(marks):
            end = marks[i + 1].start() if i + 1 < len(marks) else len(raw)
            message = raw[match.end():end].strip()
            role = match[1].casefold()
            if role in {"пользователь", "user", "клиент"}:
                users.append(message)
            if role in {"ассистент", "assistant", "бот"}:
                assistants.append(message)
        if not users:
            return cls(raw.strip()[-10000:], "", "")
        return cls(users[-1][-10000:], "\n".join(users[:-1])[-5000:], "\n".join(assistants)[-3000:])

    @property
    def subject(self) -> str:
        return self.question + "\n" + self.user_history

    @property
    def semantic_query(self) -> str:
        return ("Предыдущие вопросы: " + self.user_history[-1200:] + "\n" if self.user_history else "") + self.question[-2600:]


def date_ranges(text: str) -> list[tuple[date, date]]:
    # Contract identifiers are source identifiers, not event dates. Explicit
    # intervals must stay intervals: checking only their ends misses revisions.
    normalized = CONTRACT.sub(lambda m: " " * len(m[0]), normalize(text))
    # In a pair of alternatives the year can appear only after the last date.
    normalized = re.sub(rf"\b(\d{{1,2}} (?:{MONTH}))\s+(или|и)\s+(?:на\s+)?(\d{{1,2}} (?:{MONTH}))\s+(20\d{{2}})\b",
                        r"\1 \4 \2 \3 \4", normalized)
    found = []
    for match in DATE.finditer(normalized):
        try:
            if match["dmy"]:
                day, month, year = (int(x) for x in re.split(r"[./]", match["dmy"]))
                start = end = date(year, month, day)
            elif match["iso"]:
                start = end = date.fromisoformat(match["iso"])
            else:
                year = int(match["year"])
                if match["month"]:
                    month = next(i for i, name in enumerate(MONTHS, 1) if match["month"].startswith(name))
                    if match["day"]:
                        start = end = date(year, month, int(match["day"]))
                    else:
                        start = date(year, month, 1)
                        following = date(year + int(month == 12), month % 12 + 1, 1)
                        end = date.fromordinal(following.toordinal() - 1)
                else:
                    start, end = date(year, 1, 1), date(year, 12, 31)
            found.append((match.start(), match.end(), start, end))
        except ValueError:
            continue
    ranges = []
    offset = 0
    while offset < len(found):
        left, right, start, end = found[offset]
        if offset + 1 < len(found):
            next_left, next_right, next_start, next_end = found[offset + 1]
            bridge = normalized[right:next_left]
            if re.fullmatch(r"\s*(?:г(?:од(?:а|у)?|г)?\.?\s*)?(?:-|по|до)\s*", bridge) and start <= next_end:
                ranges.append((start, next_end))
                offset += 2
                continue
        ranges.append((start, end))
        offset += 1
    return ranges


def invalid_date(text: str) -> str:
    for match in DATE.finditer(CONTRACT.sub("", normalize(text))):
        if (match["dmy"] or match["iso"] or match["day"]) and not date_ranges(match[0]):
            return match[0]
    return ""


REVISION_DATE = re.compile(
    rf"\b(?:редакци\w*|ред\.)[^.!?\d]{{0,85}}\s+от\s+"
    rf"(\d{{1,2}}\.\d{{1,2}}\.20\d{{2}}|\d{{1,2}}\s+(?:{MONTH})\s+20\d{{2}})"
)


def event_date_ranges(text: str) -> list[tuple[date, date]]:
    """Exclude explicitly labelled document dates from the event timeline."""
    normalized = normalize(text)
    spans = [match.span(1) for match in REVISION_DATE.finditer(normalized)]
    for match in DATE.finditer(normalized):
        prefix = normalized[max(0, match.start() - 65):match.start()]
        if re.search(r"(?:закон(?:а|е|ом)?)\s+от\s*$", prefix) and match.span() not in spans:
            spans.append(match.span())
    for left, right in reversed(spans):
        normalized = normalized[:left] + " " * (right - left) + normalized[right:]
    return date_ranges(normalized)


def requested_revision(text: str, revision: str) -> bool:
    if not revision:
        return False
    return any(d.strftime("%d.%m.%Y") == revision
               for match in REVISION_DATE.finditer(normalize(text)) for d, _ in date_ranges(match[1]))


def explicit_laws(text: str) -> set[tuple[str, str]]:
    long_codes = {"гражданск": "гк", "трудов": "тк", "налогов": "нк"}
    code = (r"(?:[гтн]к(?:\s*рф)?|(?:[агк]пк|коап)(?:\s*рф)?|\d{1,4}\s*-?\s*фз|"
            r"(?:гражданск|трудов|налогов)\w+\s+кодекс\w*(?:\s+рф)?)")
    art = r"(?:ст(?:атья|ать[иею])?\.?\s*(\d{1,3}(?:\.\d{1,3})?))"
    # Preserve association when the code precedes or follows the article.
    result = set()
    for pattern, reverse in ((rf"\b({code})\s*,?\s*{art}", True),
                             (rf"\b{art}\s*(?:(?:федерального\s+)?закона\s+)?(?:№\s*)?({code})", False)):
        for left, right in re.findall(pattern, normalize(text)):
            name, article = (left, right) if reverse else (right, left)
            name = next((abbreviation for stem, abbreviation in long_codes.items() if name.startswith(stem)),
                        re.sub(r"[\s-]+|рф$", "", name))
            result.add((name, article))
    return result


def doc_law(excerpt: Excerpt) -> tuple[str, str]:
    name = normalize(excerpt.document.law).split()[0] if excerpt.document.law else ""
    return name.replace("-", ""), excerpt.document.article


def regulation_state(excerpt: Excerpt, ranges: list[tuple[date, date]]) -> str:
    doc = excerpt.document
    if not doc.revision:
        return ""
    if not ranges:
        return "архивная редакция" if doc.until else "действующая редакция в базе"
    start = date_ranges(doc.revision)[0][0]
    end = date_ranges(doc.until)[0][0] if doc.until else date.max
    matching = [(a, b) for a, b in ranges if b >= start and a < end]
    if not matching:
        return "вне запрошенной даты"
    if len(matching) != len(ranges) or any(a < start or b >= end for a, b in matching):
        return "действует на части запрошенного периода"
    return "применима на указанную дату"


class Index:
    def __init__(self, excerpts: list[Excerpt]):
        self.excerpts = excerpts
        self.by_id = {x.id: x for x in excerpts}
        self.documents = {e.document.id: e.document for e in excerpts}
        self.amendments = defaultdict(list)
        self.by_document = defaultdict(list)
        self.by_locator = defaultdict(list)
        self.list_introductions = {}
        self.postings = defaultdict(list)
        self.lengths = []
        for i, excerpt in enumerate(excerpts):
            self.by_document[excerpt.document.id].append(i)
            if not excerpt.editorial:
                self.by_locator[(excerpt.document.id, excerpt.locator)].append(i)
                if excerpt.text == excerpt.section and excerpt.text.endswith(":"):
                    self.list_introductions[(excerpt.document.id, excerpt.section)] = i
            if excerpt.document.kind == "amendment":
                self.amendments[excerpt.document.contract].append(i)
            terms = words(excerpt.text)
            counts = Counter(terms)
            for token in set(words(excerpt.section + " " + excerpt.document.title)):
                counts[token] += 0.45
            for word, count in counts.items():
                self.postings[word].append((i, count))
            self.lengths.append(max(1, len(terms)))
        self.avg = sum(self.lengths) / len(self.lengths)

    def dependencies(self, i: int, dated: bool) -> list[int]:
        """Return the source passages that qualify a retrieved legal fragment.

        Keep list introductions, split clause continuations and identifiable
        temporal notes with the operative rule, even if their words score poorly.
        """
        e = self.excerpts[i]
        if e.editorial:
            return []
        if e.document.kind == "contract":
            points = re.findall(r"\bп\.\s*(\d+(?:\.\d+)+)", normalize(e.text))
            return [j for point in dict.fromkeys(points)
                    for j in self.by_locator.get((e.document.id, f"п. {point}"), []) if j != i]
        if e.document.kind != "law":
            return []
        result = []
        intro = self.list_introductions.get((e.document.id, e.section))
        if intro is not None and intro != i:
            result.append(intro)
        if e.parent and "подп." in e.locator:
            parents = self.by_locator.get((e.document.id, e.parent), [])
            if parents:
                result.append(parents[0])
        group = self.by_locator[(e.document.id, e.locator)]
        if len(group) > 1:
            # Whole short provisions; for long provisions retain their scope and
            # the immediately following continuation, without swallowing a law.
            if len(group) <= 3:
                result.extend(group)
            else:
                result.append(group[0])
                qualifications = [j for j in group if re.match(
                    r"(?:в случае|при (?:несоблюдении|невыполнении)|положения настоящего)",
                    normalize(self.excerpts[j].text))]
                result.extend(qualifications[:1])
                # A single paragraph can itself exceed the chunk size. Its
                # continuation must retain the beginning (e.g. 'except for').
                same_paragraph = [j for j in group if self.excerpts[j].start == e.start]
                if same_paragraph:
                    result.append(same_paragraph[0])
                position = group.index(i)
                if position + 1 < len(group):
                    result.append(group[position + 1])
        if dated:
            operative = re.search(r"^(?:п\.|ч\.)\s*(\d+(?:\.\d+)*(?:-\d+)?)", e.parent or e.locator)
            for j in self.by_document[e.document.id]:
                note = self.excerpts[j]
                if not note.editorial:
                    continue
                content = normalize(note.text)
                target = re.search(r"\b(?:пункт(?:а|ом)?|част(?:ь|и|ью))\s+(\d+(?:\.\d+)*(?:-\d+)?)(?![\d.-])", content)
                child = re.search(r"\bподпункт(?:а|ом)?\s+(\d+(?:\.\d+)*(?:-\d+)?)(?![\d.-])", content)
                selected_child = re.search(r"подп\.\s*(\d+(?:\.\d+)*(?:-\d+)?)", e.locator)
                child_matches = not child or bool(selected_child and child[1] == selected_child[1])
                article_wide = not target and not child and bool(re.match(
                    r"статья\s+" + re.escape(e.document.article) + r"\b", content))
                addressed = bool(operative and target and operative[1] == target[1] and child_matches)
                adjacent = not target and 0 < e.start - note.end <= 2
                if article_wide or addressed or adjacent:
                    result.append(j)
        return [j for j in dict.fromkeys(result) if j != i]

    def lex(self, query: Query) -> tuple[list[int], dict[int, float]]:
        text = normalize(query.question)
        weighted = {w: 1.0 for w in words(text)}
        for history, weight in ((query.user_history, 0.34), (query.assistant_history, 0.13)):
            for token in words(history):
                weighted.setdefault(token, weight)
        for pattern, expansion in ALIASES:
            if re.search(pattern, normalize(query.subject)):
                for token in words(expansion):
                    weighted.setdefault(token, 0.56)
        scores = defaultdict(float)
        n = len(self.excerpts)
        for word, weight in weighted.items():
            posting = self.postings.get(word, [])
            idf = math.log1p((n - len(posting) + 0.5) / (len(posting) + 0.5))
            for i, count in posting:
                norm = 1.25 * (0.32 + 0.68 * self.lengths[i] / self.avg)
                scores[i] += weight * idf * count * 2.25 / (count + norm)
        contracts, articles, dates = self.anchors(query)
        topics = self.topics(query)
        subject = normalize(query.subject)
        foreign_procedure = bool(FOREIGN.search(subject) and FOREIGN_PROCEDURE.search(subject))
        internal_scope = bool((APPROVAL.search(text) or foreign_procedure) and not articles and not topics)
        foreign_approval = FOREIGN.search(subject) and (APPROVAL.search(text) or foreign_procedure)
        payment_timing = PAYMENT.search(text)
        rent_price = re.search(r"сколько[^.!?]{0,45}в месяц[^.!?]{0,30}помещен", text)
        base_vat = ("нк", "164") in topics and re.search(r"базов|основн|общ\w+ ставк", text)
        ceo_approval = re.search(r"одобр|гендир|генеральн\w* директор", text)
        requested_points = set(re.findall(r"\b(?:п|пункт[аеуы]?)\.?\s*(\d+(?:\.\d+)*(?:-\d+)?)", text))
        referenced = {doc.id for doc in self.referenced_documents(query.question)}
        for i, excerpt in enumerate(self.excerpts):
            if excerpt.document.id in referenced:
                scores[i] += 18
            if excerpt.document.contract and excerpt.document.contract in contracts:
                scores[i] += 5
                if payment_timing and re.search(r"оплачивает.+в течение|плата вносится", normalize(excerpt.text)):
                    scores[i] += 8
                if rent_price and re.search(r"арендная плата (?:составляет|вносится)", normalize(excerpt.text)):
                    scores[i] += 15
            if doc_law(excerpt) in articles:
                scores[i] += 5
            elif doc_law(excerpt) in topics:
                scores[i] = scores[i] * 1.25 + 3.5
            elif topics and not contracts and excerpt.document.kind == "law":
                # Amounts and words such as 'income' occur across unrelated
                # taxes. They must not outrank an explicitly named tax topic.
                scores[i] *= 0.45
            if topics and not contracts and excerpt.document.kind in {"contract", "amendment"}:
                scores[i] *= 0.54
            if (APPROVAL.search(text) or internal_scope) and not contracts and excerpt.document.kind in {"contract", "amendment"}:
                scores[i] *= 0.20
            if internal_scope:
                if excerpt.document.kind == "law":
                    scores[i] *= 0.25
                elif excerpt.document.kind == "regulation":
                    scores[i] += 3
            if foreign_approval and excerpt.document.kind == "regulation" and re.search("иностран", excerpt.text, re.I):
                scores[i] += 7
            if base_vat and doc_law(excerpt) == ("нк", "164") and excerpt.locator == "п. 3":
                scores[i] += 8
            if ("нк", "114") in articles and SEPARATE_PENALTIES.search(text) and (
                    doc_law(excerpt) == ("нк", "114") and excerpt.locator == "п. 5"):
                scores[i] += 16
            if "налог" in text and REPEATED_TAX_OFFENCE.search(text) and (doc_law(excerpt), excerpt.locator) in {
                    (("нк", "112"), "п. 2"), (("нк", "112"), "п. 3"), (("нк", "114"), "п. 4")}:
                scores[i] += 24
            if requested_points and re.search(r"\d", excerpt.locator):
                number = re.search(r"\d+(?:\.\d+)*(?:-\d+)?", excerpt.locator)[0]
                if number in requested_points:
                    scores[i] += 4 if (not contracts or excerpt.document.contract in contracts) else 0
            if excerpt.document.kind == "regulation":
                if ceo_approval and "одобрению генеральным директором" in normalize(excerpt.text):
                    scores[i] += 7
                status = regulation_state(excerpt, dates)
                if status == "вне запрошенной даты":
                    scores[i] *= 0.42
                elif status == "архивная редакция":
                    scores[i] *= 0.60
                elif status == "применима на указанную дату":
                    scores[i] *= 1.28
                if requested_revision(query.subject, excerpt.document.revision):
                    scores[i] += 7
            if excerpt.editorial:
                scores[i] *= 0.64 if dates else 0.28
            elif excerpt.document.kind == "law" and excerpt.text == excerpt.section and excerpt.text.startswith("Статья "):
                scores[i] *= 0.08
        ordered = sorted(scores, key=lambda i: (-scores[i], i))
        return [i for i in ordered if scores[i] > 0], dict(scores)

    def referenced_documents(self, question: str):
        question = normalize(question)
        return [
            doc for doc in self.documents.values()
            if doc.reference and re.search(
                r"(?<!\w)" + re.escape(normalize(doc.reference)).replace(r"\-", r"\s*-\s*")
                + r"(?!\w|/)", question
            )
        ]

    def anchors(self, query: Query) -> tuple[set[str], set[tuple[str, str]], list[tuple[date, date]]]:
        contracts = set()
        for text in (query.question, query.user_history):
            contracts.update(contract_ids(text))
            normalized = normalize(text)
            tokens = [stem(word) for word in WORD.findall(normalized)]
            for doc in self.documents.values():
                party = normalize(doc.party)
                if not party:
                    continue
                terms = [stem(word) for word in WORD.findall(party)]
                declined = len(terms) > 1 and any(tokens[i:i + len(terms)] == terms for i in range(len(tokens)))
                if declined or re.search(r"(?<!\w)" + re.escape(party) + r"(?!\w)", normalized):
                    contracts.add(doc.contract)
            if not contracts and re.search(r"\bальф(?:а|ой|е|у|ы)\b(?!-)", normalized):
                contracts.update(doc.contract for doc in self.documents.values()
                                 if normalize(doc.party).startswith("альфа-"))
            if contracts:
                break
        articles = explicit_laws(query.question) or explicit_laws(query.user_history)
        dates = event_date_ranges(query.question) or event_date_ranges(query.user_history)
        return contracts, articles, dates

    @staticmethod
    def topics(query: Query) -> set[tuple[str, str]]:
        current = normalize(query.question)
        return {(law, article) for pattern, law, article in LAW_TOPICS if re.search(pattern, current)}

    def candidates(self, query: Query, dense: list[int], width: int) -> list[int]:
        lexical, scores = self.lex(query)
        if not dense:
            return lexical[:width]
        contracts, articles, _ = self.anchors(query)
        mix = defaultdict(float)
        for weight, order in ((1.0, lexical[:width * 3]), (0.82, dense[:width * 3])):
            for rank, i in enumerate(order, 1):
                mix[i] += weight / (18 + rank)
        for i in mix:
            e = self.excerpts[i]
            if e.document.contract in contracts or doc_law(e) in articles:
                mix[i] += 0.015
            if e.editorial:
                mix[i] *= 0.64
        return sorted(mix, key=lambda i: (-mix[i], -scores.get(i, 0), i))[:width]

    def context(self, query: Query, candidates: list[int], limit: int, reranked: list[int] | None = None) -> list[Excerpt]:
        if not candidates:
            return []
        contracts, articles, dates = self.anchors(query)
        text = normalize(query.subject)
        topics = self.topics(query)
        foreign_procedure = bool(FOREIGN.search(text) and FOREIGN_PROCEDURE.search(text))
        internal_scope = bool((APPROVAL.search(text) or foreign_procedure) and not articles and not topics)
        if internal_scope:
            # Internal pre-signing checks are not a search for rules on foreign
            # taxpayers/employees. Apply this before reserving the first hit,
            # including when semantic search ranked an unrelated law first.
            candidates = [i for i in candidates if self.excerpts[i].document.kind != "law"]
            if not candidates:
                return []
        selected: list[int] = []
        per_document: Counter = Counter()
        remaining = 17500

        def add(i: int, cap: int = 8, expand: bool = True):
            nonlocal remaining
            item = self.excerpts[i]
            cost = len(item.text) + len(item.section) + 250
            if (i not in selected and len(selected) < limit and remaining >= cost
                    and per_document[item.document.id] < cap):
                selected.append(i)
                per_document[item.document.id] += 1
                remaining -= cost
                if expand:
                    for dependency in self.dependencies(i, bool(dates)):
                        add(dependency, cap=cap, expand=False)

        # Reserve a candidate for each explicitly referenced source when comparing documents.
        for contract in sorted(contracts):
            same = [i for i in candidates if self.excerpts[i].document.contract == contract
                    and self.excerpts[i].document.kind == "contract"]
            if same:
                add(same[0])
        for article in sorted(articles):
            same = [i for i in candidates if doc_law(self.excerpts[i]) == article and not self.excerpts[i].editorial]
            if same:
                add(same[0])
        if "налог" in text and REPEATED_TAX_OFFENCE.search(text):
            required = {(("нк", "112"), "п. 2"), (("нк", "112"), "п. 3"), (("нк", "114"), "п. 4")}
            for i, excerpt in enumerate(self.excerpts):
                if not excerpt.editorial and (doc_law(excerpt), excerpt.locator) in required:
                    add(i, expand=False)
        for revision in {e.document.revision for e in self.excerpts if requested_revision(query.subject, e.document.revision)}:
            same = [i for i in candidates if self.excerpts[i].document.revision == revision]
            if same:
                add(same[0])
        if not selected:
            add(next((i for i in candidates if not self.excerpts[i].editorial), candidates[0]))
        if dates and contracts:
            # The relevant delivery/payment provision alone cannot establish
            # that an agreement still applies at the user's event date.
            for i, e in enumerate(self.excerpts):
                if e.document.kind == "contract" and e.document.contract in contracts and re.search(
                        r"договор\s+(?:вступает в силу.*?и\s+)?действует\s+(?:до|с)|срок аренды", normalize(e.text)):
                    add(i)
        if re.search(r"\bсрок|\bдней|когда|качеств|приемк", text):
            for i in candidates[:5]:
                e = self.excerpts[i]
                if e.document.contract and "с даты поставки" in normalize(e.text):
                    definition = next((j for j, other in enumerate(self.excerpts)
                                       if other.document.id == e.document.id and
                                       "датой поставки считается" in normalize(other.text)), None)
                    if definition is not None:
                        add(i)
                        add(definition)
                    break
        # Keep a modified clause and its amending document in the same context.
        for i in candidates[:7]:
            e = self.excerpts[i]
            if e.document.contract in self.amendments and e.locator.startswith("п.") and e.document.kind == "contract":
                amendments = self.amendments[e.document.contract]
                number = e.locator.split()[-1]
                modifies = any(re.search(r"пункт\s+" + re.escape(number) + r"(?![\d.])", self.excerpts[j].text, re.I)
                               for j in amendments)
                if modifies:
                    add(i)
                    for j in amendments:
                        add(j)
                    break
        if FOREIGN.search(text):
            for i in candidates:
                e = self.excerpts[i]
                if (e.document.kind == "regulation" and re.search("иностран", e.text, re.I)
                        and regulation_state(e, dates) not in {"вне запрошенной даты", "архивная редакция"}):
                    add(i)
                    break
            letter = next((i for i in candidates if self.excerpts[i].document.title.startswith("Письмо комплаенс")), None)
            if letter is not None:
                add(letter)
        if APPROVAL.search(text) and re.search(r"порядок|маршрут|как.*согласов|что.*(?:провер|согласов)|этап", text):
            # A procedural question needs the mandatory route and its
            # conditional approvals together, not only the best keyword hit.
            for i, e in enumerate(self.excerpts):
                if e.document.kind == "regulation" and regulation_state(e, dates) not in {
                        "вне запрошенной даты", "архивная редакция"} and re.search(
                        r"порядок согласования|оформление согласования", normalize(e.section)):
                    add(i, cap=10)
        if dates and re.search(r"редакц|согласован|одобр|гендир", text):
            for status in ("применима на указанную дату", "действует на части запрошенного периода"):
                seen = set()
                for i in candidates:
                    e = self.excerpts[i]
                    if e.document.id not in seen and regulation_state(e, dates) == status:
                        seen.add(e.document.id)
                        add(i)
            if re.search(r"сравн|изменил|раньше и|стар\w+.*нов\w+", text):
                other = next((i for i in candidates if regulation_state(self.excerpts[i], dates)
                              == "вне запрошенной даты"), None)
                if other is not None:
                    add(other)
        if not dates and re.search(r"сравн|изменил|архивн\w+ редакц|прежн\w+ редакц", text):
            other = next((i for i in candidates if regulation_state(self.excerpts[i], dates)
                          == "архивная редакция"), None)
            if other is not None:
                add(other)
        if ("нк", "164") in self.topics(query) and re.search(r"базов|основн|общ\w+ ставк|ставк\w* ндс", text):
            base_rate = next((i for i, e in enumerate(self.excerpts) if doc_law(e) == ("нк", "164")
                              and e.locator == "п. 3" and not e.editorial), None)
            if base_rate is not None:
                add(base_rate)
        if re.search(r"сверхуроч|переработ", text) and re.search(r"оплат|компенсац", text):
            for article in ("99", "152"):
                item = next((i for i in candidates if doc_law(self.excerpts[i]) == ("тк", article)
                             and not self.excerpts[i].editorial), None)
                if item is not None:
                    add(item)

        order = list(dict.fromkeys((reranked or []) + candidates))
        for i in order:
            if len(selected) >= limit:
                break
            e = self.excerpts[i]
            if e.editorial and not dates:
                continue
            if e.document.kind == "regulation" and regulation_state(e, dates) == "вне запрошенной даты":
                continue
            if topics and not contracts and e.document.kind == "law" and doc_law(e) not in topics | articles:
                continue
            if topics and not contracts and e.document.kind != "law" and not re.search(
                    r"регламент|служебн|письм|договор|архив", text):
                continue
            if (APPROVAL.search(text) or internal_scope) and not contracts and e.document.kind in {"contract", "amendment"}:
                continue
            if internal_scope and e.document.kind == "law":
                continue
            add(i, cap=8 if e.document.contract in contracts or doc_law(e) in topics | articles else 5)
        return [self.excerpts[i] for i in selected]
