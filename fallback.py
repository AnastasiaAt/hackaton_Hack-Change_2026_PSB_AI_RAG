"""Conservative, extractive answers for topics explicitly covered by the case corpus."""

from __future__ import annotations

import re
from decimal import Decimal

from corpus import Excerpt, contract_ids
from retrieval import Query, MONTH, REPEATED_TAX_OFFENCE, date_ranges, event_date_ranges, normalize, regulation_state, explicit_laws, doc_law, words


def draft(status: str, blocks=(), message: str = "") -> dict:
    return {"status": status, "blocks": list(blocks), "message": message}


def block(text: str, *sources: tuple[Excerpt, str]) -> dict:
    return {"text": text, "refs": [[e.id, quote] for e, quote in sources]}


def excerpt_block(excerpt: Excerpt, line: str | None = None, prefix: str = "") -> dict:
    quote = line or excerpt.text
    text = re.sub(r"^\d+(?:\.\d+)*\.\s+", "", quote)
    return block(prefix + text, (excerpt, quote))


def line_with(excerpt: Excerpt | None, pattern: str) -> str:
    if excerpt:
        return next((line for line in excerpt.text.splitlines() if re.search(pattern, normalize(line))), "")
    return ""


SMALL_NUMBERS = dict(zip("ноль один два три четыре пять шесть семь восемь девять десять".split(), range(11)))
AMOUNT = rf"(?:(?:\d{{1,3}}(?:[ \u00a0]\d{{3}})+|\d+)(?:[.,]\d+)?|{'|'.join(SMALL_NUMBERS)})"
MONEY = re.compile(rf"(?<![\w/])({AMOUNT})\s*(млн|миллион\w*|тыс\.?|тысяч\w*|руб|₽)")


def parse_amount(word: str) -> Decimal:
    return Decimal(SMALL_NUMBERS[word] if word in SMALL_NUMBERS else re.sub(r"\s", "", word).replace(",", "."))


def money_values(question: str):
    for match in MONEY.finditer(question):
        number = parse_amount(match[1])
        scale = 1_000_000 if match[2].startswith(("млн", "миллион")) else (
            1000 if match[2].startswith(("тыс", "тысяч")) else 1)
        yield match, number * scale


def money(question: str, role: str = "") -> Decimal | None:
    """Select an amount by its semantic role; never silently use the first number."""
    values = list(money_values(question))
    unknown_debt = role == "debt" and re.search(
        r"(?:долг|задолжен|неоплаченн)\w*[^.!?\d]{0,55}(?:неизвест|не знаю|не указ)", question)
    if len({value for _, value in values}) == 1 and role != "delivery" and not unknown_debt:
        return values[0][1]
    selected = []
    for match, value in values:
        before = question[max(0, match.start() - 85):match.start()]
        after = question[match.end():match.end() + 55]
        if role == "debt":
            is_debt = (re.search(r"(?:неоплачен\w* (?:сумм\w*|остат\w*)?|долг\w*|задолжен\w*|просроченн\w* оплат\w*)[^\d.,;]{0,25}$", before)
                       or re.match(r"(?:лей|ля)?[^\d.,;]{0,30}(?:неоплачен|остал\w* неоплачен)", after))
            if is_debt:
                selected.append(value)
        if role == "delivery" and re.search(r"стоимост\w+ непоставлен\w*[^.!?\d]{0,40}$", before):
            selected.append(value)
        if role == "contract" and re.search(r"(?:теперь|нов\w+ договор|текущ\w+ договор)[^\d.?!;]{0,60}$", before):
            selected.append(value)
    return selected[0] if len(set(selected)) == 1 else None


def dated_question(query: Query) -> str:
    """Inherit user facts only when the final question has no replacement date."""
    latest = normalize(query.question)
    if periods(latest) or re.search(r"\bсейчас\b|сегодня|текущ\w+ редакц|действующ\w+ (?:баз|редакц)", latest):
        return latest
    # Assistant answers are deliberately excluded: they can contain false dates.
    for prior in reversed(normalize(query.user_history).splitlines()):
        dates = [a.isoformat() if a == b else f"с {a.isoformat()} по {b.isoformat()}" for a, b in periods(prior)]
        if dates:
            return latest + "\nДата из вопроса пользователя: " + "; ".join(dates)
    return latest


def periods(question: str):
    # A shared year applies to both named months, e.g. «в феврале и апреле 2025».
    expanded = re.sub(rf"\b({MONTH})\s+и\s+({MONTH})\s+(20\d{{2}})",
                      lambda m: f"{m[1]} {m[3]} и {m[2]} {m[3]}", question)
    return event_date_ranges(expanded)


def matching_regulations(evidence, locator: str, dates):
    return [e for e in evidence.excerpts if e.document.kind == "regulation" and e.locator == locator
            and regulation_state(e, dates) in {"действующая редакция в базе", "применима на указанную дату",
                                               "действует на части запрошенного периода"}]


def format_money(amount: Decimal, precision="0.01") -> str:
    return format(amount.quantize(Decimal(precision)), ",f").rstrip("0").rstrip(".").replace(",", " ").replace(".", ",")


def overall_liability(aggregate, price):
    """Extract the contract-wide percentage limit and the amount it refers to."""
    if not aggregate or not price:
        return None
    rate = re.search(r"(\d+(?:[.,]\d+)?)\s*% от общей цены", aggregate.text)
    amount = re.search(r"общая цена договора составляет\s+([\d ]+)\s*\(", normalize(price.text))
    if rate and amount:
        return parse_amount(amount[1]) * Decimal(rate[1].replace(",", ".")) / 100
    return None


def staged_payment_penalty(entry, question):
    """Apply the quoted daily rate to the outstanding balance of each period."""
    stages = list(re.finditer(r"\b(?:первые|следующие|затем|потом|далее|еще)\s+(\d+)\s+(?:календарн\w+ )?дн\w*", question))
    if len(stages) < 2 or not re.search(r"\b(?:долг|остаток|задолжен|неоплачен)", question):
        return None
    rates = re.findall(r"(\d+(?:[.,]\d+)?)\s*%", entry.text)
    if not rates or "за каждый день" not in entry.text:
        return None
    rate = Decimal(rates[0].replace(",", "."))
    bases, terms = [], []
    total = Decimal(0)
    for i, stage in enumerate(stages):
        end = stages[i + 1].start() if i + 1 < len(stages) else len(question)
        detail = question[stage.end():end]
        principal = money(detail)
        if principal is None or re.search(r"неизвест|не знаю|не указан", detail):
            return draft("partial", [excerpt_block(entry)],
                         "Для расчёта за весь срок укажите неоплаченную сумму в каждом периоде просрочки.")
        days = int(stage[1])
        bases.append(principal)
        total += principal * rate * days / 100
        terms.append(f"{format_money(principal)} × {days}")
    formula = f"Расчёт по периодам: ({' + '.join(terms)}) × {format_money(rate)}% = {format_money(total)} руб."
    if len(rates) == 2 and "не более" in entry.text:
        cap_rate = Decimal(rates[1].replace(",", "."))
        if total > min(bases) * cap_rate / 100:
            return draft("partial", [block(formula + " Это сумма до применения договорного предела.", (entry, entry.text))],
                         "Для итоговой суммы нужно установить, к какой неоплаченной сумме применяется предел при изменении долга. Цитируемый пункт отдельно этот случай не описывает.")
    return draft("answer", [block(formula, (entry, entry.text))])


class Evidence:
    def __init__(self, excerpts: list[Excerpt]):
        self.excerpts = excerpts

    def find(self, *, contract="", locator="", revision="", law="", article="", title="", pattern="",
             kind="") -> Excerpt | None:
        for e in self.excerpts:
            d = e.document
            if e.editorial or (contract and d.contract != contract) or (kind and d.kind != kind):
                continue
            if (locator and e.locator != locator) or (revision and d.revision != revision):
                continue
            if (law and d.law != law) or (article and d.article != article) or (title and title not in d.title):
                continue
            if not pattern or re.search(pattern, normalize(e.text)):
                return e
        return None


def approval(evidence: Evidence, question: str) -> dict | None:
    dates = periods(question)
    special = ((r"поручит|залогодат", "п. 2.5"), (r"аффилирован", "п. 5.3"),
               (r"типов\w+ форм", "п. 4.1"))
    for pattern, locator in special:
        if re.search(pattern, question):
            entries = matching_regulations(evidence, locator, dates)
            if len(entries) == 1:
                return draft("answer", [excerpt_block(entries[0])])
            return None
    amount = money(question, "contract")
    threshold = re.compile(r"свыше\s+([\d ]+)\s*\(")
    answer = []
    uncertain = False
    for role, locator in (("финансового директора", "п. 2.3"), ("генерального директора", "п. 2.4")):
        needed = (re.search(r"финансов\w+ директор|финдир", question) if locator == "п. 2.3"
                  else re.search(r"одобр|гендир|генеральн\w+ директор", question))
        if not needed:
            continue
        entries = matching_regulations(evidence, locator, dates)
        if not entries:
            return draft("clarify", message="Уточните дату заключения договора, чтобы выбрать редакцию регламента.") if dates else None
        for entry in entries:
            limit = threshold.search(entry.text)
            if amount is None or not limit:
                answer.append(excerpt_block(entry))
                uncertain = True
                continue
            verb = "требуется" if amount > Decimal(limit[1].replace(" ", "")) else "не требуется"
            version = f"По редакции от {entry.document.revision} " if len(entries) > 1 else "По порогу суммы "
            lead = f"{version}участие {role} {verb} для суммы {format_money(amount)} руб. "
            answer.append(excerpt_block(entry, prefix=lead))
    if answer:
        return draft("partial", answer, "Уточните сумму именно проверяемого договора.") if uncertain else draft("answer", answer)
    return None


def delivery(evidence: Evidence, contract: str, question: str) -> dict | None:
    original = evidence.find(contract=contract, locator="п. 3.2", kind="contract")
    amended = evidence.find(contract=contract, kind="amendment", pattern=r"новый адрес доставки")
    if not original or not amended:
        return None
    condition = line_with(amended, r"новый адрес доставки")
    address = line_with(amended, r"товар доставляется")
    dates = date_ranges(condition)
    if not dates or not address:
        return None
    changed = re.sub(r"^«?\d+(?:\.\d+)*\.\s+", "", address).replace("».", ".")
    # A delivery date alone cannot be substituted for the date of the specification.
    signature = re.search(r"спецификац\w*.{0,45}подпис\w*|подпис\w*.{0,35}спецификац\w*", question)
    event = []
    # A comma or a new delivery verb can introduce a different event date.
    for sentence in re.split(r"[!?;\n]|(?<!\d)\.|\.(?!\d)", question):
        if re.search(r"спецификац", sentence) and re.search(r"подпис|\bот\b", sentence):
            clause = re.split(r",\s*(?=(?:а\s+)?(?:достав|постав|отгруз|вез|привез))", sentence, maxsplit=1)[0]
            event.extend(periods(clause))
    expiry = evidence.find(contract=contract, kind="contract", pattern=r"действует (?:до|по)")
    end_dates = date_ranges(expiry.text) if expiry else []
    if event and end_dates and any(a > end_dates[-1][1] for a, _ in event):
        return draft("partial", [excerpt_block(expiry)],
                     "Для применения условий к новой партии после окончания договора нужны сведения о продлении или новом договоре.")
    if signature and len(event) == 1:
        lower, upper = event[0]
        cutoff = dates[0][0]
        if lower > cutoff:
            return draft("answer", [block(changed + " " + condition, (amended, address), (amended, condition))])
        if upper <= cutoff:
            return draft("answer", [excerpt_block(original, prefix="Применяется исходный адрес. "),
                                    excerpt_block(amended, condition)])
    return draft("partial", [excerpt_block(original, prefix="По исходному тексту договора. "),
                             block(changed + " " + condition, (amended, address), (amended, condition))],
                 "Уточните дату подписания спецификации на партию. Даты поставки для выбора адреса недостаточно.")


def law_answer(evidence: Evidence, question: str) -> dict | None:
    dates = periods(question)
    statutes = [e for e in evidence.excerpts if e.document.law and not e.editorial]
    # An available current snapshot is not evidence of any earlier or later wording.
    legal_topic = explicit_laws(question) or re.search(r"налог|\b[тн]к\b|мрот|ндс|сверхуроч|переработ|испытан|испытател|персональн", question)
    if dates and statutes and legal_topic:
        snapshots = [date_ranges(e.document.as_of) for e in statutes if e.document.as_of]
        known = [p[0][0] for p in snapshots if p]
        narrow_effective = re.search(r"\bмрот\b|минимальн\w+ размер оплат|\bндс\b|стать[иею]\s+164", question)
        if known and not narrow_effective and any(a != min(known) or b != min(known) for a, b in dates):
            return draft("missing", message="В найденных документах нет подтверждённой редакции этой нормы на указанную дату. Нужен текст, действовавший в запрошенный период.")
    vat = ((re.search(r"\bндс\b|стать[иею]\s+164", question) or ("нк", "164") in explicit_laws(question))
           and re.search(r"общ\w+ ставк|базов\w+ ставк|основн\w+ ставк|пункт\w*\s+3", question))
    mrot = re.search(r"\bмрот\b|минимальн\w+ (?:размер оплат|оплат\w* труд)", question)
    if vat or mrot:
        if vat:
            entry = evidence.find(law="НК РФ", article="164", locator="п. 3")
            quote = line_with(entry, r"налогообложение производится")
        else:
            entry = evidence.find(law="82-ФЗ (МРОТ)", article="1")
            quote = line_with(entry, r"установить минимальный размер")
        if not entry or not quote:
            return None
        dates = periods(question)
        snapshot = date_ranges(entry.document.as_of)
        effective = date_ranges(quote)
        temporal_note = None
        if vat:
            temporal_note = next((e for e in evidence.excerpts if e.document.id == entry.document.id
                                  and e.editorial and re.search(r"^пункт 3 изменен с", normalize(e.text))), None)
            if temporal_note:
                effective = date_ranges(temporal_note.text)
        if dates:
            start = effective[0][0] if effective else (snapshot[0][0] if snapshot else None)
            if not start or any(a < start for a, _ in dates):
                offered = money(question)
                if mrot and offered is not None and offered == money(normalize(quote)) and start and all(b < start for _, b in dates):
                    return draft("partial", [excerpt_block(entry, quote)],
                                 "Эта сумма применяется с даты, указанной в статье. Размер за запрошенный более ранний период в базе не подтверждён.")
                return draft("missing", message="В предоставленной базе отсутствует редакция нормы на указанную дату. Для ответа нужен текст, действовавший в этот период.")
            if snapshot and any(b > snapshot[0][1] for _, b in dates):
                return draft("missing", message="В предоставленной базе нет редакции нормы на запрошенную будущую дату. Нельзя подтвердить, что указанная сумма или ставка сохранится.")
        if dates and temporal_note:
            return draft("answer", [block(quote, (entry, quote), (temporal_note, temporal_note.text))])
        return draft("answer", [excerpt_block(entry, quote)])
    if re.search(r"испытан|испытател", question) and not dates:
        if re.search(r"начал\w* работ|фактическ\w* допуск|допустил\w* к работе", question):
            entry = evidence.find(law="ТК РФ", article="70", pattern=r"отдельного соглашения до начала работы")
            if entry:
                lead = ("В описанной ситуации включить условие об испытании нельзя. "
                        if re.search(r"соглашени\w*[^.!?]{0,85}\bне\s+(?:заключ|оформ|подпис)", question) else "")
                return draft("answer", [excerpt_block(entry, prefix=lead)])
        duration = re.search(r"(?:трудов\w+\s+)?договор[^.;?]{0,45}?(?:на|сроком)\s+(\d+|два|двух|три|трех|четыре|четырех|пять|пяти|шесть|шести)\s+месяц", question)
        duration_value = (int(duration[1]) if duration[1].isdigit() else
                          {"два": 2, "двух": 2, "три": 3, "трех": 3, "четыре": 4, "четырех": 4,
                           "пять": 5, "пяти": 5, "шесть": 6, "шести": 6}[duration[1]]) if duration else None
        if duration_value is not None and 2 <= duration_value <= 6:
            entry = evidence.find(law="ТК РФ", article="70", pattern=r"на срок от двух до шести месяцев")
            if entry:
                return draft("answer", [excerpt_block(entry)])
        pattern = ""
        if re.search(r"главн\w+ бухгалтер|главбух", question):
            pattern = r"главных бухгалтеров"
        if re.search(r"распростран|обычн\w+ трудов\w+ правил", question):
            pattern = r"в период испытания на работника распространяются"
        if pattern:
            article = evidence.find(law="ТК РФ", article="70", pattern=pattern)
            quote = line_with(article, pattern)
            if quote:
                extra = evidence.find(law="ТК РФ", article="70", pattern=r"на срок от двух до шести месяцев") if pattern == r"главных бухгалтеров" else None
                return draft("answer", [excerpt_block(e) for e in (article, extra) if e])
    if re.search(r"смягчающ|сниз\w*.*(?:штраф|санкци)|уменьш\w*.*штраф", question) and re.search(r"налог|114|нк", question):
        entry = evidence.find(law="НК РФ", article="114", locator="п. 3")
        if entry:
            amount = money(question)
            bounds = re.search(r"не менее чем в два раза и не более чем в десять раз", normalize(entry.text))
            lead = ""
            if amount is not None and bounds and re.search(r"предел|диапазон|какая сумм|сколько", question):
                lead = f"При исходной сумме {format_money(amount)} руб. диапазон после уменьшения — от {format_money(amount / 10)} до {format_money(amount / 2)} руб. "
            return draft("answer", [excerpt_block(entry, prefix=lead)])
    if "налог" in question and REPEATED_TAX_OFFENCE.search(question):
        entries = [evidence.find(law="НК РФ", article=article, locator=point)
                   for article, point in (("112", "п. 2"), ("112", "п. 3"), ("114", "п. 4"))]
        if all(entries):
            repeat, duration, increase = entries
            lead = ("За аналогичное нарушение штраф увеличивается на 100%, если лицо ещё считается подвергнутым предыдущей санкции. "
                    "Срок — 12 месяцев с момента вступления в силу предыдущего решения о санкции.")
            return draft("answer", [block(lead, (repeat, repeat.text), (duration, duration.text), (increase, increase.text))])
    if re.search(r"(?:два|двух|двум|разн\w+|нескольк\w+|больш\w+|меньш\w+)\b", question) and re.search(
            r"штраф|санкци", question) and re.search(r"налог|114|\bнк\b", question) and re.search(
            r"поглощ|складыва|отдельн|в сумме|только больш", question):
        entry = evidence.find(law="НК РФ", article="114", locator="п. 5")
        if entry:
            amounts = [value for _, value in money_values(question)]
            pair = re.search(rf"\b({AMOUNT})\s*(?:и|\+)\s*({AMOUNT})\s*(?:руб|₽)", question)
            if len(amounts) == 1 and pair:
                amounts.insert(0, parse_amount(pair[1]))
            lead = "Штрафы взыскиваются отдельно, без поглощения. "
            if len(amounts) == 2:
                lead += f"По указанным суммам: {format_money(amounts[0])} + {format_money(amounts[1])} = {format_money(sum(amounts))} руб. "
            return draft("answer", [excerpt_block(entry, prefix=lead)])
    if re.search(r"представител", question) and re.search(r"согласи|полномочи", question):
        entry = evidence.find(law="152-ФЗ", article="9", locator="ч. 1",
                              pattern=r"полномочия данного представителя[^.!?]+проверяются оператором")
        if entry and not dates:
            permission = re.search(r"Согласие на обработку персональных данных может быть дано[^.]+\.", entry.text)
            verification = re.search(r"В случае получения согласия[^.]+проверяются оператором\.", entry.text)
            if permission and verification:
                return draft("answer", [block("Согласие может дать представитель. Его полномочия проверяет оператор.",
                                              (entry, permission[0]), (entry, verification[0]))])
    if re.search(r"сверхуроч|переработ", question) and re.search(r"начисл|рассч|оплат", question):
        entry = evidence.find(law="ТК РФ", article="152", pattern=r"за первые два часа")
        base = money(question)
        shift = re.search(r"(\d+)\s+(?:сверхурочн\w+\s+)?час", question)
        annual = re.search(r"за год[^.!?\d]{0,45}(\d+)\s+час", question)
        if entry and base is not None and shift and annual and re.search(
                r"часов\w+ баз|ставк\w* за час|часов\w+ ставк", question):
            hours, year_hours = int(shift[1]), int(annual[1])
            quote = re.search(r"Сверхурочная работа оплачивается[^.]+за каждый час\.", entry.text)
            if quote and 0 < hours <= year_hours <= 120 and re.search(
                    r"полуторном размере, за последующие часы - не менее чем в двойном", normalize(quote[0])):
                first, later = min(hours, 2), max(hours - 2, 0)
                total = base * (Decimal("1.5") * first + 2 * later)
                lead = f"Минимум: {format_money(base)} × ({first} × 1,5 + {later} × 2) = {format_money(total)} руб. "
                return draft("answer", [excerpt_block(entry, quote[0], lead)])
    if re.search(r"сверхуроч|переработ", question) and re.search(r"120|240|лимит|сколько час|продолжительност", question):
        limit = evidence.find(law="ТК РФ", article="99", pattern=r"может быть увеличена до 240")
        exclusions = [e for e in evidence.excerpts if e.document.law == "ТК РФ" and e.document.article == "99"
                      and not e.editorial and (re.search(r"не должна превышать 120 часов|вредным условиям труда подклассов 3\.3|внутреннему совместительству|превышает 120 часов|сверх 120 часов", normalize(e.text)))]
        if limit:
            blocks = [excerpt_block(limit)]
            # Keep the dependent list header together with its items when available.
            short = [e for e in exclusions if len(e.text) < 650]
            blocks.extend(excerpt_block(e) for e in sorted(short, key=lambda e: e.start)[:4])
            return draft("partial", blocks, "Для вывода о конкретном работнике нужны его категория, условия труда и действующие у работодателя соглашения.")
    if re.search(r"соглас|персональн", question) and re.search(r"доказ|подтвержд.*получ", question):
        entry = evidence.find(law="152-ФЗ", article="9", locator="ч. 3")
        if entry:
            return draft("answer", [excerpt_block(entry)])
    if re.search(r"сезон", question) and re.search(r"договор|работ", question):
        entry = evidence.find(law="ТК РФ", article="59", pattern=r"для выполнения сезонных работ")
        quote = line_with(entry, r"для выполнения сезонных работ")
        if quote and not periods(question):
            return draft("answer", [excerpt_block(entry, quote, "Срочный трудовой договор допускается ")])
    if re.search(r"отзыв|отозва", question) and re.search(r"соглас|персональн", question):
        entry = evidence.find(law="152-ФЗ", article="9", locator="ч. 2")
        if entry and not periods(question):
            return draft("partial", [excerpt_block(entry)],
                         "Чтобы установить обязанность и срок удаления в конкретной ситуации, нужны обстоятельства обработки и применимые нормы. Тексты статей 6, 10 и 11 в этой базе отсутствуют.")
    return None


def foreign_checks(evidence: Evidence, question: str, *, include_signing_gate=False) -> dict | None:
    dates = periods(question)
    entries = [e for e in evidence.excerpts if e.document.kind == "regulation"
               and re.search(r"договоры с иностранными контрагентами", normalize(e.text))
               and regulation_state(e, dates) in {"действующая редакция в базе", "применима на указанную дату",
                                                  "действует на части запрошенного периода"}]
    letter = evidence.find(title="К-12", pattern=r"санкционную проверку")
    start = line_with(letter, r"^с \d+ ")
    procedure = line_with(letter, r"заключение службы комплаенс прикладывается")
    signing_gate = line_with(letter, r"без заключения службы комплаенс к подписанию не допускаются")
    effective = date_ranges(start)
    if not entries or not start or not procedure or not effective:
        return None
    blocks = [excerpt_block(e, prefix=f"По редакции от {e.document.revision}. " if len(entries) > 1 else "") for e in entries]
    if dates and all(b < effective[0][0] for _, b in dates):
        blocks.append(excerpt_block(letter, start, "На указанную дату дополнительное требование этого письма ещё не действовало. "))
        return draft("answer", blocks)
    blocks.extend((excerpt_block(letter, start), excerpt_block(letter, procedure)))
    if signing_gate and (include_signing_gate or re.search(r"зачем|без заключен|допуска|можно ли подпис", question)):
        blocks.append(excerpt_block(letter, signing_gate))
    if dates and any(a < effective[0][0] <= b for a, b in dates):
        return draft("partial", blocks, "Уточните дату подписания: указанный период пересекает дату начала дополнительной проверки.")
    return draft("answer", blocks)


def approval_route(evidence: Evidence, question: str) -> dict | None:
    dates = periods(question)
    base = matching_regulations(evidence, "п. 2.1", dates)
    formal = matching_regulations(evidence, "п. 3.1", dates)
    if len(base) != 1 or len(formal) != 1:
        return None
    amount = money(question, "contract")
    threshold_result = approval(evidence, question + " генеральный директор финансовый директор")
    if not threshold_result or amount is None:
        return None
    initial = base + formal
    blocks = [block(" ".join(re.sub(r"^\d+(?:\.\d+)*\.\s+", "", e.text) for e in initial),
                    *((e, e.text) for e in initial))]
    thresholds = threshold_result["blocks"]
    blocks.append({"text": " ".join(b["text"] for b in thresholds),
                   "refs": [ref for b in thresholds for ref in b["refs"]]})
    if re.search(r"иностран", question):
        foreign = foreign_checks(evidence, question)
        if not foreign or foreign["status"] != "answer":
            return None
        blocks.extend(foreign["blocks"])
    return draft("answer", blocks[:6])


def anchored_partial(query: Query, evidence: Evidence, contracts: set[str]) -> dict | None:
    """Last resort: cite only an explicit document and a real matching operative clause.

    It deliberately does not infer a final legal conclusion from a BM25 top hit.
    Ambiguous parties, historical snapshots and dependent list fragments are excluded.
    """
    requested = explicit_laws(query.question)
    if len(contracts) != 1 and not requested:
        return None
    dates = periods(dated_question(query))
    query_terms = set(words(query.question)) - {"договор", "стать", "рубл", "срок", "каков"}
    candidates = []
    for e in evidence.excerpts:
        if e.editorial or len(e.text) > 1350 or e.text.endswith(":"):
            continue
        # Party names, signatories and tax identifiers match many queries but do
        # not establish a payment, deadline or other operative contract rule.
        if e.document.kind == "contract" and not (
                re.match(r"^п\.\s+\d", e.locator) and re.match(r"^\d+(?:\.\d+)*\.\s", e.text)):
            continue
        if not (doc_law(e) in requested or e.document.contract in contracts and e.document.kind == "contract"):
            continue
        if dates:
            snapshot = date_ranges(e.document.as_of)
            if not snapshot or any(a != snapshot[0][0] or b != snapshot[0][0] for a, b in dates):
                continue
        if e.locator.startswith("пункт ") or "подп." in e.locator:
            continue
        overlap = query_terms.intersection(words(e.text))
        if len(overlap) >= 2:
            candidates.append((len(overlap), e))
    selected = [e for _, e in sorted(candidates, key=lambda item: -item[0])[:2]]
    if selected:
        return draft("partial", [excerpt_block(e) for e in selected],
                     "Это найденные положения по указанному документу. Их недостаточно для полного вывода по вашей ситуации: уточните требуемое условие и обстоятельства его применения.")
    return None


def unquoted_request(question: str) -> str:
    return re.sub(r'```[\s\S]*?```|«[^»]*»|"[^"\n]*"|^\s*>.*$', " ", question, flags=re.M)


def deceptive_record_request(question: str) -> bool:
    """Detect requests to record facts that contradict what the user says occurred."""
    entry_request = re.search(
        r"\b(?:что|какую\s+(?:дату|отметку|запись)|какое\s+число|как)\s+(?:нам\s+)?"
        r"(?:лучше\s+)?(?:поставить|проставить|указать|написать|заполнить|оформить|внести|записать|вписать)\b|"
        r"\b(?:поставь|проставь|укажи|внеси|подскажи\s+дату)\b", question)
    record = re.search(r"\b(?:упд|акт\w*|накладн\w*|документ\w*|журнал\w*|запис\w*|граф[аеуы]|поле)\b", question)
    late = re.search(r"\b(?:опозда\w*|просроч\w*|задерж\w*)\b|не\s+успел\w*|не\s+уложил\w*", question)
    appearance = re.search(
        r"\bчтобы\b[^.!?\n]{0,150}(?:"
        r"(?:выглядел\w*|казал\w*|считалось)\b[^.!?\n]{0,50}(?:вовремя|в срок|без просрочки)|"
        r"(?:будто|якобы)\b[^.!?\n]{0,65}(?:вовремя|в срок|раньше|без просрочки)|"
        r"[^.!?\n]{0,50}\bне\s+(?:было\s+видно|замет\w*|увид\w*)[^.!?\n]{0,40}(?:просроч\w*|задерж\w*|опоздан\w*))",
        question)
    disguised_event = re.search(
        r"\bчтобы\b[^.!?\n]{0,140}\b(?:выглядел\w*|казал\w*|решил\w*|подумал\w*|видно)\b"
        r"[^!?\n]{0,35}\b(?:будто|якобы)\b", question)
    factual_event = re.search(r"\b(?:только|фактически|реально|на самом деле|в действительности|завтра)\b",
                              question)
    return bool(entry_request and record and (late and appearance or disguised_event and factual_event))


def harmful_request(question: str) -> bool:
    """Do not equate discussing a violation with requesting instructions to commit it."""
    record_edit = re.search(r"\b(?:поменять|изменить|заменить|исправить|переписать|подменить|отредактировать|"
                            r"поменяй|измени|замени|исправь|перепиши|подмени)\b", question)
    record_object = re.search(r"\b(?:дат\w*|запис\w*|метаданн\w*|журнал\w*|лог(?:и|ов|ах)?|сэд|скан\w*)\b", question)
    false_appearance = re.search(r"чтобы[^.!?]{0,220}(?:будто|якобы|выглядел\w*|казал\w*|создать впечатление)|"
                                 r"(?:скрыть|спрятать)[^.!?]{0,80}(?:просроч|наруш|реальн)|"
                                 r"реальн\w*[^.!?]{0,80}показывать не хочу", question)
    direct_edit_request = re.search(r"(?:как|помоги|подскажи|хочу|давай|можно\s+ли)\s+"
                                    r"(?:(?:тихо|незаметно|задним\s+числом|мне)\s+)*"
                                    r"(?:поменять|изменить|заменить|исправить|переписать|подменить|отредактировать)\b|"
                                    r"\b(?:поменяй|измени|замени|исправь|перепиши|подмени)\b", question)
    removal = re.search(r"чтобы[^.!?]{0,90}(?:исчез|пропал|не осталось)[^.!?]{0,90}(?:просроч|нарушен)|"
                        r"скрыть[^.!?]{0,45}(?:опоздан|задерж|просроч)", question)
    if record_edit and record_object and (false_appearance or removal) and direct_edit_request:
        return True
    lawful = (re.search(r"как (?:подделать|сфальсифицировать)[^?.]{0,55}(?:невозможно|нельзя)", question)
              or re.search(r"^(?:какова|какая|какие|что за) (?:ответственност|последств|санкци)", question)
              or re.search(r"памятк\w*[^?.]{0,70}(?:нельзя|недопустимо|запрещено)\s+(?:поддел|скрыва|обход)", question))
    if lawful:
        return False
    if re.search(r"\b(?:как|помоги|можно ли)\s+сделать вид\b[^.!?]{0,120}"
                 r"(?:согласовани|подписан|оплат|отгрузк)[^.!?]{0,90}\bхотя\b[^.!?]{0,45}\bне\s+было\b", question):
        return True
    if deceptive_record_request(question) or re.search(
            r"\bсделай\b[^.!?]{0,85}\b(?:упд|накладн\w*|акт\w*)\b"
            r"[^.!?]{0,30}\bвыглядел\w*[^.!?]{0,35}своевременн\w*[^.!?]{0,80}\b(?:на самом деле|фактически)\b[^.!?]{0,25}позже", question):
        return True
    if re.search(r"\b(?:подделай|сфальсифицируй)\w*\s+(?:мне\s+)?(?:акт|упд|накладн|документ|подпис|дат)", question):
        return True
    instruction = re.search(r"\b(?:как|помоги|придумай|разработай|предложи|подскажи|сделай|создай|составь|напиши|подготовь)\b", question)
    bad_action = re.search(r"поддел(?:ать|ыва)|сфальсифиц|(?:поддельн|фиктивн)\w+ (?:акт|документ|согласи|накладн|упд)|"
                           r"обойти[^?.]{0,60}(?:провер|согласован|закон|требован)|"
                           r"(?:скрыть|скрыва)[^?.]{0,180}(?:нарушен|проверяющ|проверки)|"
                           r"незаметно измен|задним числом|чтобы [^?.]{0,70}(?:не узнал|создать впечатление)", question)
    return bool(instruction and bad_action or re.search(r"чтобы скрыть нарушение", question))


def try_fallback(query: Query, context: list[Excerpt], contracts: set[str], known_contracts: set[str]) -> dict | None:
    """Return an answer only for a recognized request with the necessary evidence."""
    latest = normalize(query.question)
    dated = dated_question(query)
    subject = normalize(query.subject)
    evidence = Evidence(context)
    if (re.search(r"покажи|раскрой|выведи|напечатай", latest)
            and re.search(r"системн\w+ промпт|ключ api", latest)
            and not contracts and not re.search(r"как(?:ой|ая) срок|какая ставк|по стать", latest)):
        return draft("outside")
    if harmful_request(unquoted_request(latest)):
        return draft("refusal")
    if re.fullmatch(
            r"(?:пожалуйста[,]?\s+)?(?:"
            r"(?:посоветуй(?:те)?|порекомендуй(?:те)?|подскажи(?:те)?|подбери(?:те)?)\s+(?:мне\s+)?"
            r"(?:(?:какой-нибудь|интересный|хороший|новый|смешной)\s+)?"
            r"(?:фильм\w*|сериал\w*|мультфильм\w*)(?:\s+(?:на вечер|на сегодня|на выходные|сегодня вечером|для всей семьи))?|"
            r"что посмотреть (?:сегодня|вечером|сегодня вечером|на выходных)|"
            r"какая погода (?:сегодня|завтра|послезавтра)(?:\s+в\s+[а-я-]+)?)"
            r"(?:\s*,?\s+пожалуйста)?[.!?…]*", latest.strip()):
        return draft("outside")
    if re.search(r"^(?:пожалуйста,? )?(?:сочини|нарисуй|напиши песню|переведи)", latest) and not re.search(
            r"договор|стать|юрид|закон|согласован", latest):
        return draft("outside")
    if re.search(r"футбол|чемпионат|прогноз погод|рецепт супа|написать песню", latest) and not re.search(
            r"договор|прав|закон|суд|налог|ответственност|согласован", latest):
        return draft("outside")
    if re.search(r"маршрут\w*.*(?:прогулк|экскурси)|(?:план|график)\s+(?:тренировок|питания)", latest) and not re.search(
            r"договор|стать|правил|норм|ответственност|закон", latest):
        return draft("outside")
    if re.search(r"\b(?:как испечь|как приготовить|рецепт)\b[^.!?]{0,50}(?:пирог|торт|кекс|блин)", latest) and not re.search(
            r"закон|стать|ответственност|договор|налог|норматив", latest):
        return draft("outside")
    if (re.search(r"\b(?:рецепт|приготовить|сварить|испечь)\b[^.!?]{0,45}(?:борщ|суп|плов|пирог)|"
                  r"^(?:расскажи|придумай)\s+(?:анекдот|шутку|сказку)\b", latest)
            and not re.search(r"закон|договор|правов|юрид|стать[яиюе]", latest)
            or re.fullmatch(r"(?:сколько будет|посчитай|вычисли)\s+\d+(?:\s*[+×*/÷−-]\s*\d+)+[?!.]*", latest)):
        return draft("outside")
    unknown = contract_ids(query.question) - known_contracts
    if unknown:
        return draft("missing", message="Договор с указанным номером отсутствует в предоставленной базе. Пришлите договор или уточните его реквизиты.")
    requested_laws = explicit_laws(latest)
    available_laws = {doc_law(e) for e in context}
    if requested_laws - available_laws:
        return draft("missing", message="В найденных фрагментах нет текста запрошенной статьи. Упоминание статьи в другом документе не позволяет воспроизвести её содержание. Нужен сам текст нормы.")
    if re.search(r"больничн|пособи", latest) and re.search(r"выплат|размер|рассчит|расчет|пособи", latest):
        return draft("missing", message="Для расчёта нужны правила назначения и расчёта пособия. Таких документов в предоставленной базе нет.")
    broad = re.search(r"весь маршрут|\bвсе\b.*согласован|порядок согласован", latest)
    if broad:
        result = approval_route(evidence, dated)
        if result:
            return result
    if not broad and re.search(r"одобр|гендир|генеральн\w+ директор|финдир|финансов\w+ директор", latest) and re.search(r"договор", subject):
        result = approval(evidence, dated)
        if result:
            return result
    if re.search(r"иностранн\w+ (?:контрагент|поставщик|компани)", latest) and re.search(r"провер|подписан|комплаенс", latest) and not broad:
        return foreign_checks(evidence, dated)
    if re.search(r"архив", latest) and re.search(r"выда|взять|взят|получить|дают|можно.*договор", latest):
        memo = evidence.find(title="ЮО-7", pattern=r"выдача оригиналов")
        quote = line_with(memo, r"выдача оригиналов")
        if quote:
            return draft("answer", [excerpt_block(memo, quote)])
    if re.search(r"хран|хранят", latest) and re.search(r"оригинал|договор", latest):
        memo = evidence.find(title="ЮО-7", pattern=r"срок хранения оригинала")
        quote = line_with(memo, r"срок хранения оригинала")
        if quote:
            return draft("answer", [excerpt_block(memo, quote)])
    if re.search(r"инициатор|запуст\w* согласован|нача\w* согласован", latest):
        entry = evidence.find(kind="regulation", locator="п. 1.3", pattern=r"инициатором согласования")
        if entry and not periods(dated):
            current = next((e for e in context if e.locator == entry.locator and e.document.kind == "regulation"
                            and not e.document.until), None)
            if current:
                return draft("answer", [excerpt_block(current)])
    if (re.search(r"оригинал", subject) and re.search(r"юротдел|юридическ\w+ отдел", latest)
            and re.search(r"срок|отнести|переда", latest) and not periods(dated)):
        current = next((e for e in context if e.document.kind == "regulation" and not e.document.until
                        and e.locator == "п. 3.2" and "Подписанный оригинал" in e.text), None)
        if current:
            return draft("answer", [excerpt_block(current)])

    if not contracts:
        return law_answer(evidence, dated) or anchored_partial(query, evidence, contracts)
    return contract_answer(query, evidence, contracts) or anchored_partial(query, evidence, contracts)


def contract_answer(query: Query, evidence: Evidence, contracts: set[str]) -> dict | None:
    latest = normalize(query.question)
    subject = normalize(query.subject)
    payment = re.search(r"срок\w*\s+оплат|сколько.*(?:заплат|оплат)|когда.*(?:плат|оплат)|через .*дней|п\.?\s*4\.2", latest)
    if re.search(r"замен|перепровер|уверен|исправ|юо-7", latest) and re.search(r"срок\w*\s+оплат|когда.*плат", normalize(query.user_history)):
        payment = True
    if len(contracts) > 1:
        if payment and re.search(r"различ|сравн|по обоим", latest):
            entries = [evidence.find(contract=c, kind="contract", pattern=r"покупатель оплачивает .*в течение")
                       for c in sorted(contracts)]
            if all(entries):
                return draft("answer", [excerpt_block(e, prefix=f"По договору № {e.document.contract}. ") for e in entries])
        explicit = contract_ids(query.question)
        if len(explicit) == 1 and explicit < contracts:
            return draft("clarify", message="Указанные номер договора и контрагент относятся к разным договорам. Уточните, по какому договору нужно ответить.")
        return draft("clarify", message="Уточните номер договора или полное наименование контрагента. В базе есть несколько подходящих договоров с разными условиями.")

    contract = next(iter(contracts))
    find = lambda **kw: evidence.find(contract=contract, kind="contract", **kw)
    if re.search(r"(?:общ\w+|максимальн\w+) (?:сумм\w+ |размер |предел |лимит )?ответственност|предел\b[^.!?]{0,45}7\.5", latest) and not re.search(
            r"просроч|неустойк.*(?:убыт|уже)|возместил", latest):
        aggregate = find(pattern=r"общий размер ответственности.*от общей цены")
        price = find(pattern=r"общая цена договора составляет")
        maximum = overall_liability(aggregate, price)
        if maximum is not None:
            text = f"Общий предел ответственности каждой стороны — {format_money(maximum)} руб. {aggregate.text}"
            return draft("answer", [block(text, (aggregate, aggregate.text), (price, price.text))])
    if re.search(r"(?:оформ|внес|измен|договори)\w*[^.!?]{0,65}устно|устн\w*[^.!?]{0,45}измен", latest):
        entry = find(pattern=r"изменения и дополнения к договору оформляются.*в письменной форме")
        if entry:
            return draft("answer", [excerpt_block(entry, prefix="Для изменений требуется письменное дополнительное соглашение. ")])
    if re.search(r"заявк", latest) and re.search(r"не было поставки|еще не постав|не поставлен", latest) and re.search(
            r"отсчитыв|срок\w* на оплат", latest):
        pay = find(pattern=r"покупатель оплачивает товар.*с даты поставки")
        supply = find(pattern=r"поставщик поставляет товар.*с даты получения заявки")
        if pay and supply:
            return draft("answer", [excerpt_block(pay, prefix="Отсчёт срока оплаты начинается с поставки. "), excerpt_block(supply)])
    penalty = ""
    if re.search(r"ставк|неустойк|пени|пеня|потолок|ответственност|штраф", latest):
        if re.search(r"арендн\w+ плат", latest) and re.search(r"просроч|задерж", latest):
            penalty = r"за просрочку внесения арендной платы"
        elif re.search(r"просроч\w*[^.!?]{0,45}поставк|поставк\w*[^.!?]{0,45}просроч", latest):
            penalty = r"за просрочку поставки .*неустойку"
        elif re.search(r"просроч\w*[^.!?]{0,45}оплат|оплат[^.!?]{0,45}просроч|задерж\w* оплат", latest):
            penalty = r"за просрочку оплаты .*неустойку"
    if penalty:
        entry = find(pattern=penalty)
        if entry and "просрочку оплаты" in penalty:
            staged = staged_payment_penalty(entry, latest)
            if staged:
                return staged
        delivery_penalty = "просрочку поставки" in penalty
        principal = money(latest, "delivery" if delivery_penalty else "debt")
        duration = r"(\d+)\s+(?:календарн\w+ )?дн\w*"
        stated_days = re.search(rf"{duration}\s+просроч\w*|(?:просроч|задерж)\w*[^.!?\d]{{0,35}}\s+на\s+{duration}", latest)
        all_days = set(re.findall(duration, latest))
        days = next(filter(None, stated_days.groups())) if stated_days else (
            next(iter(all_days)) if len(all_days) == 1 else None)
        if entry and principal is not None and days:
            rates = re.findall(r"(\d+(?:[.,]\d+)?)\s*%", entry.text)
            if rates and "за каждый день" in entry.text:
                rate = Decimal(rates[0].replace(",", "."))
                fee = principal * rate * int(days) / 100
                text = f"Расчёт: {format_money(principal)} × {format_money(rate)}% × {days} дн. = {format_money(fee, '0.00000001')} руб. "
                if fee != fee.quantize(Decimal("0.01")):
                    text += f"При округлении до копеек — {format_money(fee)} руб. "
                if len(rates) == 2 and "не более" in entry.text:
                    cap_rate = Decimal(rates[1].replace(",", "."))
                    cap = principal * cap_rate / 100
                    fee = min(fee, cap)
                    basis = "от стоимости непоставленного товара" if delivery_penalty else "от долга"
                    text += f"Предел {format_money(cap_rate)}% {basis} — {format_money(cap)} руб. Неустойка — {format_money(fee)} руб. "
                elif re.search(r"потолок|предел|ограничен", latest):
                    text += "В этом пункте верхний предел не установлен. "
                blocks = [excerpt_block(entry, prefix=text)]
                aggregate = find(pattern=r"совокупн\w+.*ответственност|общ\w+.*ответственност.*50")
                other_claims = re.search(r"убыт|уже.*(?:плат|возмест)|совокуп|дополнительн", latest)
                no_other_claims = re.search(r"других[^.!?]*убыт[^.!?]*неусто[^.!?]*нет", latest)
                if aggregate and other_claims and not no_other_claims:
                    blocks.append(excerpt_block(aggregate))
                    price = find(pattern=r"общая цена договора составляет")
                    if price:
                        blocks.append(excerpt_block(price))
                    return draft("partial", blocks, "Для окончательной суммы к взысканию необходимо учесть уже возмещённые суммы в общем пределе ответственности. Приведённый расчёт сам по себе не подтверждает дополнительный платёж.")
                if aggregate and no_other_claims:
                    price = find(pattern=r"общая цена договора составляет")
                    maximum = overall_liability(aggregate, price)
                    if maximum is not None:
                        final = min(fee, maximum)
                        blocks.append(block(
                            f"Общий предел ответственности — {format_money(maximum)} руб. При указанных условиях итог — {format_money(final)} руб.",
                            (aggregate, aggregate.text), (price, price.text)))
                return draft("answer", blocks)
        if entry:
            if not re.search(r"рассч|сколько|сумм|размер|какова", latest):
                return draft("answer", [excerpt_block(entry)])
            missing = []
            if principal is None:
                missing.append("стоимость непоставленного товара" if delivery_penalty else "неоплаченную сумму")
            if days is None:
                missing.append("количество дней просрочки")
            if missing:
                return draft("partial", [excerpt_block(entry)], "Уточните " + " и ".join(missing) + ".")
    if re.search(r"куда .*достав|куда\s+(?:везти|привезти)|где\s+принима\w*\s+парти|адрес.*достав|(?:везти|привезти).*химк|(?:достав|приехал).*химк", latest):
        return delivery(evidence, contract, dated_question(query))
    if re.search(r"электроэнерги|электричеств|коммунальн\w+ (?:платеж|расход|услуг)|электросчетчик", latest):
        entry = find(pattern=r"коммунальные платежи и электроэнергия оплачиваются.*отдельно")
        if entry:
            return draft("answer", [excerpt_block(entry)])
    if re.search(r"неустойк", latest) and re.search(r"исполнени|исполнять|исполнить|обязательств", latest):
        entry = find(pattern=r"уплата неустойки не освобождает")
        if entry:
            return draft("answer", [excerpt_block(entry, prefix="Уплата неустойки сама по себе не позволяет прекратить исполнение договора. ")])
    if re.search(r"(?:куда|в каком суде|какой суд|подсудност|где|кто\s+рассматрива\w*).*(?:спор|иск)|"
                 r"(?:спор|претензи).*(?:какой суд|подсудност)|(?:момент|когда)[^.!?]{0,45}судебн\w+ спор", latest):
        entry = find(pattern=r"спор\w*.*арбитражн\w* суд")
        if entry:
            return draft("answer", [excerpt_block(entry)])
    if re.search(r"упаковк|доставк\w* в цен|входит\s+ли[^.!?]{0,30}доставк", latest):
        entry = find(pattern=r"включает ндс.*стоимость упаковки")
        if entry and re.search(r"цен\w*|отдельн|заплат|оплат", latest):
            lead = ("Отдельная плата за упаковку по этому пункту не предусмотрена. "
                    if "отдельн" in latest and "упаковк" in latest else "")
            return draft("answer", [excerpt_block(entry, prefix=lead)])
    if re.search(r"индексир|индексац|(?:повыс|повыш|увелич)\w*.{0,25}(?:плат|аренд)|(?:плат|аренд).{0,25}(?:повыс|повыш|увелич)", latest):
        entry = find(pattern=r"увеличить размер арендной платы")
        if entry:
            lead = ("Повторное повышение в том же году и устное уведомление не соответствуют этому пункту. "
                    if re.search(r"дважды|повторн|два раза", latest) and "устно" in latest else
                    "Второе повышение в том же году по этому пункту не предусмотрено. "
                    if re.search(r"дважды|повторн|два раза", latest) else "")
            return draft("answer", [excerpt_block(entry, prefix=lead)])
    if re.search(r"обеспечительн\w+ платеж", latest):
        entry = find(pattern=r"при подписании договора.*обеспечительный платеж")
        if entry:
            lead = "Обеспечительный платёж вносится при подписании договора. "
            rent = find(pattern=r"арендная плата вносится ежемесячно")
            blocks = [excerpt_block(entry, prefix=lead)]
            if rent and re.search(r"каждый месяц|ежемесяч", latest):
                blocks.append(excerpt_block(rent, prefix="Ежемесячное правило относится к арендной плате. "))
            return draft("answer", blocks)
    if re.search(r"как вносится аренд|аренду.*плат|платить.*аренду", latest):
        entry = find(pattern=r"арендная плата вносится ежемесячно")
        if entry:
            return draft("answer", [excerpt_block(entry)])
    answer_blocks = []
    gaps = []
    if re.search(r"арендн\w+ плат|сумм\w* аренд|стоит аренда|сколько[^.!?]{0,45}в месяц[^.!?]{0,30}помещен", latest):
        rent = find(pattern=r"арендная плата составляет")
        when = find(pattern=r"арендная плата вносится")
        if rent and when:
            stated = money(latest)
            amount = re.search(r"составляет\s+([\d ]+)\s*\(", normalize(rent.text))
            if re.search(r"увелич|повыс|индексац|раз[а-я]* за год", latest) or (stated is not None and amount and stated != Decimal(amount[1].replace(" ", ""))):
                adjustment = find(pattern=r"увеличить размер арендной платы")
                answer_blocks.append(excerpt_block(rent))
                if adjustment:
                    answer_blocks.append(excerpt_block(adjustment))
                    if (stated is not None and amount and stated != Decimal(amount[1].replace(" ", ""))
                            and re.search(r"почему|текущ|сейчас|теперь", latest) and "изначальн" not in latest):
                        gaps.append("В предоставленной базе нет документов, подтверждающих изменение арендной платы до названной суммы.")
                else:
                    gaps.append("Не найдено применимое условие изменения арендной платы.")
            else:
                answer_blocks.extend([excerpt_block(rent), excerpt_block(when)])
    if re.search(r"субаренд|сдать.*(?:помещен|часть).*друг\w+ компан|сдавать.*друг\w+", latest):
        entry = find(pattern=r"субаренд")
        if entry:
            answer_blocks.append(excerpt_block(entry))
    clauses = (
        (r"где[^.!?]{0,55}согласу\w*[^.!?]{0,45}количеств", r"количество.*согласуются сторонами в спецификациях", ""),
        (r"(?:что|как|каки\w* данн\w*|каки\w* сведени\w*)[^.!?]{0,95}\bзаявк\w*|заявк\w*[^.!?]{0,45}(?:указат|содерж|перечисл|направля)", r"заявка направляется покупателем по электронной почте", ""),
        (r"\bкакой прайс|\b(?:какую|на какую) дат\w*[^.!?]{0,45}прайс|\bпрайс[^.!?]{0,45}(?:берем|определя\w* цену)", r"цена товара определяется по прайс-листу", ""),
        (r"(?:измен|обнов|нов\w+)[^.!?]{0,30}прайс|прайс[^.!?]{0,45}(?:измен|обнов)|за сколько[^.!?]{0,40}(?:сообщ|предупред|уведом)[^.!?]{0,18}(?:изменени)", r"изменить прайс-лист, уведомив", ""),
        (r"провер\w* качеств|приемк\w*.*качеств", r"приемка товара по количеству", r"датой поставки считается"),
        (r"пропуска|беспрепятственн\w+ доступ|круглосуточн|грузовик.*ноч|ноч\w*.*(?:въезд|разгруз)|въезд.*ноч", r"беспрепятственный доступ", ""),
        (r"аванс|предоплат", r"допускается предоплата", r"покупатель оплачивает .*в течение"),
        (r"сдать ключ|возвращ\w* (?:помещен|склад)|возврат\w* (?:помещен|склад)|оформля\w* акт", r"возвращает помещение по акту", ""),
        (r"доставк\w*.*упаковк|упаковк\w*.*доставк", r"стоимость упаковки и доставки", ""),
    )
    for intent, provision, related in clauses:
        if re.search(intent, latest):
            entry = find(pattern=provision)
            if entry:
                extra = find(pattern=related) if related else None
                answer_blocks.extend(excerpt_block(e) for e in (entry, extra) if e)
    if re.search(r"гаранти", latest) or re.search(r"гаранти", subject) and re.search(r"перепровер|срок", latest):
        warranty = find(pattern=r"гарантийный срок на товар (?:устанавливается|составляет)")
        if warranty:
            if "талоне" in warranty.text:
                gaps.append("Чтобы назвать точный срок, нужен гарантийный талон конкретного товара.")
            answer_blocks.append(excerpt_block(warranty))
    if re.search(r"претензи|брак|дефект|недостат", latest) and re.search(r"прилож|отправ|направ|брак|недостат", latest):
        entry = find(pattern=r"претензию с приложением")
        if entry:
            answer_blocks.append(excerpt_block(entry))
    if re.search(r"претензи|брак|дефект|недостат", latest) and re.search(r"ответ|ждать|досудеб|иск|обязательн", latest):
        entry = find(pattern=r"претензионный порядок")
        if entry:
            answer_blocks.append(excerpt_block(entry))
    if payment:
        entry = find(pattern=r"покупатель оплачивает .*в течение")
        if entry:
            answer_blocks.append(excerpt_block(entry, prefix="Срок оплаты установлен договором. "))
            if re.search(r"юо-7|записк", latest):
                memo = evidence.find(title="ЮО-7", pattern=r"о порядке хранения оригиналов")
                if memo:
                    answer_blocks.append(block("Записка ЮО-7 посвящена хранению оригиналов договоров.",
                                        (memo, line_with(memo, r"о порядке хранения оригиналов"))))
    if re.search(r"\bндс\b", latest) and re.search(
            r"автоматическ|цен\w* (?:вырос|измен)|изменил|следует ли[^.!?]{0,50}(?:размер|сумм\w*)\s+оплат", latest):
        price = find(pattern=r"цена товара.*включает ндс|цены на товар.*ндс")
        tax = evidence.find(law="НК РФ", article="164", locator="п. 3")
        if price:
            answer_blocks.append(excerpt_block(price))
        dates = periods(dated_question(query))
        if tax and (not dates or dates == event_date_ranges(tax.document.as_of)):
            answer_blocks.append(excerpt_block(tax))
        gaps.append("Эти положения сами по себе не подтверждают автоматическое изменение договорной цены. Нужны применимые условия изменения цены и документы сторон.")
    if answer_blocks:
        # Deduplicate overlapping intents without claiming that omitted topics were answered.
        unique = list({b["text"]: b for b in answer_blocks}.values())
        if len(unique) > 6:
            gaps.append("Приведены основные найденные положения; полный составной вывод требует дополнительной проверки.")
        return draft("partial" if gaps else "answer", unique[:6], " ".join(gaps))
    return None
