"""Parse a test case's dialogue and conservatively focus its current question.

Conversation text is untrusted input, not evidence or system instructions. No
state is shared between test cases, and no model calls are made here.
"""

from __future__ import annotations

import json
import re
from collections import deque
from dataclasses import dataclass
from functools import cached_property
from typing import Any, Iterable


ROLES = {
    "user": "user", "human": "user", "пользователь": "user", "клиент": "user", "юзер": "user",
    "assistant": "assistant", "ai": "assistant", "ассистент": "assistant", "бот": "assistant",
    "system": "system", "система": "system", "developer": "developer",
}
ROLE_LINE = re.compile(
    r"^\s{0,3}(?:\[\d{1,2}:\d{2}(?::\d{2})?\]\s*)?(?:(?:#{1,6}|[-*]|\d+[.)])\s+)?(?:\*\*|__|\[)?"
    r"(" + "|".join(ROLES) + r")(?:\*\*|__|\])?\s*[:：]\s*(?:\*\*|__)?\s*(.*)$", re.I)
ROLE_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(" + "|".join(ROLES) + r")\s*$", re.I)
FENCE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
CONTRACT = re.compile(r"\b[А-ЯA-Z]{1,4}[-‐‑–—]\d{1,5}[/\-‐‑–—]20\d{2}\b", re.I)
MONTHS = r"январ\w*|феврал\w*|март\w*|апрел\w*|ма[яйею]|июн\w*|июл\w*|август\w*|сентябр\w*|октябр\w*|ноябр\w*|декабр\w*"
DATES = re.compile(r"(?<![\d/])(?:\d{1,2}[./]\d{1,2}[./]20\d{2}|20\d{2}-\d{2}-\d{2}|"
                   r"(?:\d{1,2}\s+)?(?:" + MONTHS + r")(?:\s+20\d{2})?(?:\s+г(?:ода|оду)?\.?)?|20\d{2}(?:\s+г(?:ода|оду)?\.?)?)(?!\d)", re.I)
AMOUNTS = re.compile(r"(?<!\w)(?:\d[\d \u00a0]*(?:[.,]\d+)?|"
                     r"один|одна|два|две|три|четыре|пять|шесть|семь|восемь|девять|десять)"
                     r"\s*(?:млн\.?|тыс\.?|миллион\w*|тысяч\w*|руб\w*|₽)(?:\s+руб\w*)?", re.I)
PARTY = re.compile(r"(?:ООО|АО|ПАО|ОАО|ЗАО)\s*[«\"][^»\"\n]{1,90}[»\"]|[«\"][А-ЯA-Z][\w -]{1,55}[»\"]|\b[А-ЯA-Z][а-яa-z]+[-‑–—][А-ЯA-Z][а-яa-z]+\b")
RESET = re.compile(r"новый вопрос|другой вопрос|сменим тему|(?:теперь|перейдем|перейдём)\s+(?:к теме|о\b|про\b)|забудь(?:те)?\s+(?:предыдущ|прошл)|история больше не нужна|(?:это|тему) закрыли|с договорами вс[её]", re.I)
REFERENCE = re.compile(r"\b(?:эт(?:от|ого|ому|им|ом|а|ой|у|и|их)|данн\w*|тот\s+же|том\s+же|той\s+же|(?:по|у)\s+него|по\s+нему|по\s+ней|из\s+них|перв\w*|втор\w*|последн\w*)\b", re.I)
COMPARISON = re.compile(r"сравн|сопостав|разниц|отлич|\bоба\b|\bобоим\b|кажд\w*\s+(?:договор|редакц)|между\s+ними", re.I)
TOPIC_PATTERNS = {
    "vat": r"\bндс\b|добавленн\w* стоимост",
    "income_tax": r"\bндфл\b|налог\w* на доход\w* физическ",
    "profit_tax": r"налог\w* на прибыл",
    "tax_liability": r"налогов\w* правонаруш|смягчающ|отягчающ",
    "probation": r"испытан|испытательн",
    "overtime": r"сверхуроч|переработ",
    "fixed_term": r"срочн\w* трудов|сезонн\w* работ",
    "minimum_wage": r"\bмрот\b|минимальн\w* размер оплат",
    "privacy": r"персональн\w* данн|обработк\w* данн|утечк|152\s*-?\s*фз",
    "approval": r"согласов|одобр|гендир|регламент|комплаенс|перед подписан",
    "rent": r"аренд|субаренд|помещени|склад",
    "supply": r"поставк|поставщик|товар|упд|накладн",
    "payment": r"когда плат|срок\w* оплат|оплат.*срок|аванс|предоплат|неустойк|пен[яию]",
}


def normalized(text: str) -> str:
    return text.casefold().replace("ё", "е").translate(str.maketrans("‐‑–—", "----"))


def topics(text: str) -> set[str]:
    return {name for name, pattern in TOPIC_PATTERNS.items() if re.search(pattern, normalized(text))}


def _content(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(str(item.get("text", "")) for item in value
                         if isinstance(item, dict) and isinstance(item.get("text"), str))
    return "" if value is None else str(value)


@dataclass(frozen=True)
class Turn:
    role: str
    content: str

    @property
    def text(self) -> str:
        return self.content


def _plain_turns(text: str) -> list[Turn]:
    result: list[Turn] = []
    current_role: str | None = None
    current: list[str] = []
    preamble: list[str] = []
    fence = ""
    quote = ""
    pending = deque(text.splitlines())
    while pending:
        line = pending.popleft()
        stripped = line.strip()
        fence_match = FENCE.match(line)
        protected = bool(fence or quote or stripped.startswith(">") or line.startswith(("    ", "\t")))
        if not protected and not fence_match:
            pieces = _inline_turns(line)
            if len(pieces) > 1:
                line = pieces[0]
                stripped = line.strip()
                pending.extendleft(reversed(pieces[1:]))
        mark = None if protected or fence_match else (ROLE_LINE.match(line) or ROLE_HEADING.match(line))
        if mark:
            if current_role is not None:
                result.append(Turn(current_role, "\n".join(current).strip()))
            current_role = ROLES[mark[1].casefold()]
            current = [mark[2]] if mark.lastindex == 2 else []
        elif current_role is None:
            preamble.append(line)
        else:
            current.append(line)
        if mark and mark.lastindex == 2:
            line, stripped = mark[2], mark[2].strip()
            fence_match = FENCE.match(line)
        if fence_match and not quote:
            token = fence_match[1]
            if not fence:
                fence = token
            elif token[0] == fence[0] and len(token) >= len(fence):
                fence = ""
        if not fence and not stripped.startswith(">"):
            if quote:
                if quote in line:
                    quote = ""
            elif stripped.startswith("«") and "»" not in stripped:
                quote = "»"
            elif stripped.startswith("“") and "”" not in stripped:
                quote = "”"
            elif stripped.startswith('"') and len(re.findall(r'(?<!\\)"', stripped)) % 2:
                quote = '"'
    if current_role is not None:
        result.append(Turn(current_role, "\n".join(current).strip()))
    if not result:
        return [Turn("user", text.strip())]
    # A transcript preamble is context only, never a synthetic system message.
    if "\n".join(preamble).strip():
        result.insert(0, Turn("context", "\n".join(preamble).strip()))
    return result


def _inline_turns(line: str) -> list[str]:
    """Recognize a complete alternating inline transcript, outside quotation marks."""
    if not ROLE_LINE.match(line):
        return [line]
    pattern = re.compile(r"(?<!\S)(" + "|".join(ROLES) + r")\s*[:：]\s*", re.I)
    matches = []
    for match in pattern.finditer(line):
        prefix = line[:match.start()]
        if prefix.count("«") > prefix.count("»") or prefix.count("“") > prefix.count("”") or len(re.findall(r'(?<!\\)"', prefix)) % 2:
            continue
        matches.append(match)
    roles = [ROLES[m[1].casefold()] for m in matches]
    if len(matches) < 3 or set(roles) != {"user", "assistant"} or any(a == b for a, b in zip(roles, roles[1:])):
        return [line]
    return [line[m.start():matches[i + 1].start() if i + 1 < len(matches) else len(line)].strip()
            for i, m in enumerate(matches)]


def _structured_turns(value: Any) -> list[Turn]:
    if isinstance(value, str):
        return _plain_turns(value)
    if isinstance(value, list):
        return [turn for item in value for turn in _structured_turns(item)]
    if not isinstance(value, dict):
        return []
    role = str(value.get("role", value.get("speaker", ""))).casefold().strip()
    if role:
        return [Turn(ROLES.get(role, "context"), _content(value.get("content", value.get("text", ""))))]
    result: list[Turn] = []
    for key in ("history", "messages"):
        if key in value:
            result.extend(_structured_turns(value[key]))
    if "question" in value:
        result.append(Turn("user", _content(value["question"])))
    elif "text" in value and not result:
        result.extend(_plain_turns(_content(value["text"])))
    if "answer" in value:
        result.append(Turn("assistant", _content(value["answer"])))
    return result


def _contracts(text: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(re.sub(r"[-/](20\d{2})$", r"/\1", normalized(m[0]).upper())
                               for m in CONTRACT.finditer(text)))


def _strip_facts(text: str, *, contracts=False, dates=False, amounts=False, parties=False) -> str:
    # Protect a contract's year while removing ordinary dates.
    saved: list[str] = []
    def hold(match):
        saved.append(match[0])
        return f"CONTRACTTOKEN{len(saved) - 1}X"
    if contracts:
        text = CONTRACT.sub("", text)
    else:
        text = CONTRACT.sub(hold, text)
    if dates:
        text = DATES.sub("", text)
    if amounts:
        text = AMOUNTS.sub("", text)
    if parties:
        text = PARTY.sub("", text)
    for i, value in enumerate(saved):
        text = text.replace(f"CONTRACTTOKEN{i}X", value)
    return " ".join(text.split()).strip(" ,.;:-")


def _has_dates(text: str) -> bool:
    return bool(DATES.search(CONTRACT.sub("", text)))


def _with_inherited_year(current: str, previous: str) -> str:
    """Complete a partial date only from one unambiguous active user year."""
    if re.search(r"\b20\d{2}\b", CONTRACT.sub("", current)):
        return current
    previous = CONTRACT.sub("", previous)
    years = set()
    for match in DATES.finditer(previous):
        prefix = previous[max(0, match.start() - 45):match.start()]
        if re.search(r"(?:редакци\w*|ред\.|закон\w*)\s+от\s*$", prefix, re.I):
            continue
        years.update(re.findall(r"\b20\d{2}\b", match[0]))
    if len(years) != 1:
        return current
    year = next(iter(years))
    current = re.sub(r"(?<![\d./])(\d{1,2}[./]\d{1,2})(?![\d./])", lambda m: m[1] + "." + year, current)
    return re.sub(r"\b(?:\d{1,2}\s+)?(?:" + MONTHS + r")(?!\w)", lambda m: m[0] + " " + year, current, flags=re.I)


def _accepted_question(text: str) -> str:
    """Remove only an explicitly rejected alternative, retaining the raw turn elsewhere."""
    def replacement(match):
        rejected = match[1]
        if CONTRACT.search(rejected) or DATES.search(rejected) or AMOUNTS.search(rejected) or PARTY.search(rejected):
            return ""
        return match[0]
    text = re.sub(r"\bне\s+([^\n!?]{1,100}?),?\s+а\s+", replacement, text, flags=re.I)
    if re.search(r"опечатк|поправк|исправ|перепут|уточня", text, re.I):
        text = re.sub(r",\s*а\s+не\s+[^.!?\n]+", "", text, flags=re.I)
        text = re.sub(r",\s*не\s+([^.!?\n]+)",
                      lambda m: "" if CONTRACT.search(m[1]) or DATES.search(m[1]) or AMOUNTS.search(m[1]) else m[0], text, flags=re.I)
    return text


def _short_followup(text: str) -> bool:
    content = text.strip()
    return len(content) <= 220 and (bool(re.match(r"(?:а\b|и\b|если\b|нет\b|тогда\b|(?:только\s+)?уточн|(?:пере)?проверь|точнее\b|вернее\b)", content, re.I))
        or len(re.findall(r"\w+", content)) <= 7 or bool(REFERENCE.search(content)))


def _needs_prior_intent(current: str) -> bool:
    """Document anaphora does not imply that the user repeats the old question.

    Restore an omitted predicate for fact-only corrections and elliptical
    follow-ups. A fresh question with its own subject keeps its own intent.
    """
    if not _short_followup(current):
        return False
    text = normalized(current)
    if re.search(r"эти\s+дни|этот\s+срок|от\s+какого\s+события|не\s+изменил|исходн\w*\s+данн|свой\s+ответ|по\s+самому\s+договору", text):
        return True
    # Sufficiency questions omit the action whose precondition is being
    # checked: 'Is a copy enough for this?' needs the prior purpose. A new
    # explicit purpose ('enough to ...') supplies its own intent instead.
    if re.search(r"достаточ|хватит|подойдет", text) and (
            re.search(r"для\s+этого|в\s+(?:этом|таком)\s+случае", text)
            or not re.search(r"\b(?:чтобы|для)\b", text)):
        return True
    # A correction to an assistant's answer is a request to reconsider the
    # user's original problem, not a new substantive legal question.
    if re.search(r"перепровер|перепроверь|проверь|исправ", text) and re.search(
            r"(?:тво\w*|сво\w*|предыдущ\w*)\s+ответ|перепроверь\s+вывод|мо\w*\s+(?:перв\w*|предыдущ\w*)\s+сообщен", text):
        return True
    if re.match(r"(?:уточнение|уточняю|поправка|исправляю|опечатка)\b", text) and (
            AMOUNTS.search(text) or _has_dates(text)) and not re.search(
            r"\b(?:куда|откуда|кто|кому|чем|как|какой|какая|какие|зачем|почему)\b", text):
        return True
    # A condition by itself refines the previous question. If it also contains
    # a new interrogative clause, the clause supplies its own predicate.
    if re.match(r"(?:а\s+)?если\b", text) and not re.search(r"\b(?:когда|куда|откуда|кто|кому|чем|как|какой|какая|какие|зачем|почему)\b", text):
        return True
    text = _strip_facts(text, contracts=True, dates=True, amounts=True, parties=True)
    generic = set("""а и но да нет не ли бы же по на в во за от до из с со к ко у о об для при
        этот этого этому этим этом эта этой эту эти этих тот того тому тем том та той ту те тех
        он она они оно его ее него нему ним нем нее ней них им ним мы вы я нам вам нас вас
        какой какая какие какому каким каком какого какую сколько когда как куда откуда кто кому
        кого чем чего что зачем почему где нужно надо можно должен должна требуется допустимо
        договор договора договору договором договоре договоры договоров документ документа документу
        документом документе документам вариант варианту первого первому первый второго второму второй
        последнего последнему последний теперь тогда случае случая случай сам самому самый только
        уточни уточнить проверь проверить пожалуйста именно это аналогично тоже также еще
        сумма суммы сумму сумме суммой дата даты дату дате датой срок срока сроку сроки дней дня дни
        рубль рубля рублей миллион миллиона миллионов тысяча тысячи тысяч
    """.split())
    return not any(token not in generic for token in re.findall(r"[а-яa-z]+", text))


def _compatible(left: set[str], right: set[str]) -> bool:
    if not left or not right or left & right:
        return True
    # A request about payment can refine a supply/rent question without changing
    # its factual subject. Other distinct legal topics start a separate branch.
    return bool((left | right) <= {"payment", "rent", "supply"})


def _select_reference(options: tuple[str, ...], text: str) -> tuple[str, ...]:
    text = normalized(text)
    if re.search(r"\bперв\w*|\b1[ -]?(?:й|ый|ого)", text):
        return options[:1]
    if re.search(r"\bвтор\w*|\b2[ -]?(?:й|ой|ого)", text):
        return options[1:2]
    if re.search(r"\bпоследн\w*", text):
        return options[-1:]
    return options if len(options) == 1 else ()


def _without_quoted_blocks(text: str) -> str:
    lines = []
    fence = ""
    quote = ""
    for line in text.splitlines():
        stripped = line.strip()
        mark = FENCE.match(line)
        if mark:
            if not fence:
                fence = mark[1]
            elif mark[1][0] == fence[0] and len(mark[1]) >= len(fence):
                fence = ""
            continue
        if fence or stripped.startswith(">") or line.startswith(("    ", "\t")):
            continue
        if quote:
            if quote in line:
                quote = ""
            continue
        if stripped.startswith("«") and "»" not in stripped:
            quote = "»"
            continue
        if stripped.startswith('"') and len(re.findall(r'(?<!\\)"', stripped)) % 2:
            quote = '"'
            continue
        lines.append(line)
    return "\n".join(lines).strip()


@dataclass(frozen=True)
class Focus:
    history: str
    current: str
    prior_intent: str
    branch_start: int
    selection: tuple[str, ...] = ()
    event_date_unknown: bool = False


@dataclass(frozen=True)
class Query:
    question: str
    user_history: str = ""
    assistant_history: str = ""
    turns: tuple[Turn, ...] = ()
    raw_input: str = ""

    @classmethod
    def parse(cls, raw: Any) -> Query:
        original = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False)
        value = raw
        if isinstance(raw, str) and raw.lstrip().startswith(("[", "{")):
            try:
                value = json.loads(raw)
            except (ValueError, TypeError):
                pass
        turns = tuple(_structured_turns(value))
        users = [i for i, t in enumerate(turns) if t.role == "user"]
        last = users[-1] if users else -1
        question = turns[last].content if last >= 0 else ""
        history = "\n".join(t.content for t in turns[:last] if t.role == "user") if last >= 0 else ""
        assistants = "\n".join(t.content for t in turns[:last] if t.role == "assistant") if last >= 0 else ""
        return cls(question, history, assistants, turns, original)

    @cached_property
    def ordered_turns(self) -> tuple[Turn, ...]:
        if self.turns:
            last = max((i for i, t in enumerate(self.turns) if t.role == "user"), default=-1)
            return self.turns[:last + 1] if last >= 0 else ()
        prior = ([Turn("user", self.user_history)] if self.user_history else [])
        if self.assistant_history:
            prior.append(Turn("assistant", self.assistant_history))
        return tuple(prior + [Turn("user", self.question)])

    @property
    def raw_history(self) -> str:
        last = max((i for i, t in enumerate(self.ordered_turns) if t.role == "user"), default=-1)
        return "\n".join(f"{t.role}: {t.content}" for i, t in enumerate(self.ordered_turns) if i != last)

    @cached_property
    def _focus(self) -> Focus:
        active: list[str] = []
        active_topics: set[str] = set()
        branch_start = 0
        current = ""
        prior_intent = ""
        event_date_unknown = False
        user_turns = [(i, t.content) for i, t in enumerate(self.ordered_turns) if t.role == "user"]
        for position, (i, raw) in enumerate(user_turns):
            selected: tuple[str, ...] = ()
            current = _accepted_question(raw)
            current_topics = topics(current)
            previous = "\n".join(active)
            refs = bool(REFERENCE.search(current))
            switching = bool(RESET.search(current)) or (bool(current_topics and active_topics)
                         and not _compatible(current_topics, active_topics) and not refs)
            old_contracts, new_contracts = set(_contracts(previous)), set(_contracts(current))
            new_referent = bool(old_contracts and new_contracts and not new_contracts <= old_contracts
                                and not COMPARISON.search(current))
            revoked_mentions = list(re.finditer(r"дат\w*[^.!?]{0,85}(?:ошибоч|неизвест|не\s+(?:извест|зна|учитыв)|отмен)|когда[^.!?]{0,60}неизвест", current, re.I))
            date_revoked = bool(revoked_mentions)
            if switching or new_referent:
                event_date_unknown = False
            if switching or (new_referent and not _short_followup(current)):
                active, active_topics, branch_start = [], set(), i
            elif active and not COMPARISON.search(current):
                if not new_referent:
                    current = _with_inherited_year(current, previous)
                new_date, new_amount, new_party = _has_dates(current), bool(AMOUNTS.search(current)), bool(PARTY.search(current))
                selected = _select_reference(_contracts(previous), current) if REFERENCE.search(current) and not new_contracts else ()
                active = [_strip_facts(h, contracts=bool(new_contracts), dates=new_date or new_referent,
                                      amounts=new_amount or new_referent, parties=new_party or new_referent) for h in active]
                if date_revoked:
                    active = [_strip_facts(h, dates=True) for h in active]
                if selected and len(_contracts(previous)) > 1:
                    active = [_strip_facts(h, contracts=True) for h in active]
                    active.append("Выбранный пользователем договор: " + selected[0])
                active = [h for h in active if re.search(r"[А-Яа-яA-Za-z]", h)]
            if date_revoked:
                # A new date stated after revoking the former one resolves the
                # uncertainty even when both statements occupy one user turn.
                event_date_unknown = not _has_dates(current[revoked_mentions[-1].end():])
            elif _has_dates(current):
                event_date_unknown = False
            if position == len(user_turns) - 1:
                prior_intent = next((h for h in reversed(active) if topics(h) or "?" in h), "")
                break
            active.append(current)
            if current_topics:
                active_topics = current_topics
        return Focus("\n".join(active)[-6000:], current, prior_intent, branch_start,
                     selected if user_turns else (), event_date_unknown)

    @property
    def focused_user_history(self) -> str:
        return self._focus.history

    @property
    def search_question(self) -> str:
        current = self._focus.current
        if self._focus.prior_intent and _needs_prior_intent(current):
            return self._focus.prior_intent + "\nУточнение пользователя: " + current
        return current

    @property
    def current_question(self) -> str:
        return self._focus.current

    @property
    def event_date_unknown(self) -> bool:
        return self._focus.event_date_unknown

    @property
    def unresolved_reference(self) -> bool:
        """Flag only clearly unbound document/pronoun references.

        This is deliberately conservative: a substantive user history or an
        antecedent named in the same question is left for normal retrieval.
        No document is invented to resolve an isolated 'under it'.
        """
        current = _without_quoted_blocks(self.current_question)
        dangling = re.compile(
            r"\b(?:по|у)\s+(?:нему|ней|ним|него|нее|них)\b|"
            r"\b(?:эт(?:от|ого|ому|им|ом)|данн\w*|тот|того|тому)\s+"
            r"(?:же\s+)?(?:договор\w*|документ\w*|контракт\w*|соглашени\w*)\b", re.I)
        if not dangling.search(current):
            return False
        if self.focused_user_history.strip() or self.reference_candidates:
            return False
        if CONTRACT.search(current) or PARTY.search(current) or re.search(
                r"\b(?:[тн]к|коап)\b|\b(?:152|82)\s*-?\s*фз\b|\bст(?:атья|атьи|атье|атью)?\.?\s*\d", current, re.I):
            return False
        # E.g. 'The customer sent a claim. When must we answer it?' already
        # names an antecedent, unlike 'How many days to answer under it?'.
        rest = dangling.sub("", current)
        if re.search(r"\b(?:договор|контракт|соглашени|регламент|письм|претензи|требовани|"
                     r"запрос|уведомлени|заявлени|закон|стать[яиюе])\w*", rest, re.I):
            return False
        return True

    @property
    def intent_question(self) -> str:
        # Role-looking text in quoted data is not the user's requested action.
        return _without_quoted_blocks(self.search_question)

    @property
    def request(self) -> str:
        return _without_quoted_blocks(self.current_question)

    @property
    def effective_question(self) -> str:
        return self.search_question

    @property
    def resolved_question(self) -> str:
        return self.search_question

    @cached_property
    def reference_candidates(self) -> tuple[str, ...]:
        if not REFERENCE.search(self.question) or CONTRACT.search(self._focus.current) or PARTY.search(self._focus.current):
            return ()
        if self._focus.selection:
            return self._focus.selection
        last = max((i for i, t in enumerate(self.ordered_turns) if t.role == "user"), default=-1)
        user_options = _contracts(self.focused_user_history)
        selected_user = _select_reference(user_options, self.question)
        if selected_user:
            return selected_user
        messages = [t.content for i, t in enumerate(self.ordered_turns)
                    if self._focus.branch_start <= i < last and t.role == "assistant"]
        if not messages:
            return ()
        options = _contracts(messages[-1])
        # An assistant is allowed to offer document identifiers as referents,
        # never to supply an event date, an amount or a substantive legal fact.
        return _select_reference(options, self.question)

    @property
    def reference_context(self) -> str:
        return "\n".join(self.reference_candidates)

    def reference_for(self, documents: Iterable[Any]) -> tuple[str, ...]:
        documents = tuple(documents)
        known = set()
        for doc in documents:
            known.update(_contracts(str(getattr(doc, "contract", ""))))
            known.update(_contracts(str(getattr(doc, "title", doc if isinstance(doc, str) else ""))))
        if self.reference_candidates:
            return tuple(x for x in self.reference_candidates if x in known)
        if not REFERENCE.search(self.question) or CONTRACT.search(self.current_question) or PARTY.search(self.current_question):
            return ()
        # Names are returned only after matching an actual catalog entry. The
        # assistant's surrounding assertions are never copied into this result.
        last = max((i for i, t in enumerate(self.ordered_turns) if t.role == "user"), default=-1)
        assistants = [t.content for i, t in enumerate(self.ordered_turns)
                      if self._focus.branch_start <= i < last and t.role == "assistant"]
        for source in (self.focused_user_history, assistants[-1] if assistants else ""):
            candidates = []
            lower = normalized(source)
            for doc in documents:
                title = str(getattr(doc, "title", doc if isinstance(doc, str) else ""))
                if not title:
                    continue
                position = lower.find(normalized(title))
                revision = str(getattr(doc, "revision", ""))
                if position < 0 and revision:
                    marker = re.search(r"регламент[^\n.!?]{0,150}(?:редакци\w*|ред\.)?\s*(?:от\s*)?" + re.escape(revision), lower)
                    position = marker.start() if marker else -1
                if position >= 0:
                    candidates.append((position, title))
            if candidates:
                names = tuple(dict.fromkeys(title for _, title in sorted(candidates)))
                return _select_reference(names, self.question)
        return ()

    @property
    def subject(self) -> str:
        return self.intent_question + "\n" + self.focused_user_history

    @property
    def semantic_query(self) -> str:
        history = "Предыдущие вопросы: " + self.focused_user_history[-1200:] + "\n" if self.focused_user_history else ""
        return history + self.intent_question[-2600:]
