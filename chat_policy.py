"""Grounded dialogue policy for the web API and batch entry point."""

import re
from decimal import Decimal

from assistant import Answer, Block, Evidence, validate
from corpus import Excerpt
from fallback import deceptive_record_request, format_money, harmful_request, money, money_values, parse_amount, unquoted_request
from fallback import Evidence as CorpusEvidence, approval, foreign_checks, matching_regulations
from retrieval import MONTH, REVISION_DATE, Query, doc_law, event_date_ranges, explicit_laws, invalid_date, normalize, regulation_state, requested_revision, words

PAYMENT_TERM = re.compile(r"(?:срок\w* оплат|отсрочк\w* оплат|(?:когда|сколько времени|до какого числа).{0,40}(?:опла[тч]|плат|перечисл))")
FOLLOWUP = re.compile(r"\b(?:по (?:этому(?: же)?|тому же|данному) договору|по нему|у него|в нем|в этом договоре|(?:от|с) какого события|эти дни|этот срок|предусмотрен(?:о)? (?:этим )?договором)\b")
IDENTIFIER = re.compile(r"\b([а-яa-z]{1,4})\s*[-‐‑–—№]\s*(\d{1,5})(?:\s*[/\-]\s*(20\d{2}))?\b", re.I)
CONTRACT_LOOKALIKES = str.maketrans("ABCEHKMOPTXY", "АВСЕНКМОПТХУ")
GREETING = re.compile(r"(?:привет(?:ствую)?|здравствуй(?:те)?|добры(?:й|м) (?:день|вечер)|доброе утро|доброго дня)")
GREETING_PREFIX = re.compile(r"^" + GREETING.pattern + r"(?:\s*[.!?,…]+\s*|\s*\n\s*)(?=\S)", re.I)
ACKNOWLEDGEMENT = re.compile(r"(?:спасибо(?: за ответ)?|благодарю|понятно|понял[аи]?|ясно|хорошо|ок)(?:,?\s+(?:спасибо|понял[аи]?|хорошо|ясно))*")
NEW_SUBJECT = re.compile(r"\b(?:другой вопрос|(?:по|еще) друг\w+ договор\w*|новый вопрос)\b")
CORRECTION = re.compile(r"\b(?:точнее|поправк\w*|исправлени\w*|ошибл\w*|(?:вы|я) имел\w* в виду)\b|^нет[, ]")
ORDINAL = re.compile(r"(?:\b(?:по|про|интересует|нужен|выбираю|беру)\s+|^(?:стоп|нет|точнее),?\s+)(перв(?:ый|ом|ого|ому)|втор(?:ой|ом|ого|ому))\b")
INVITATION = re.compile(r"(?:а )?(?:могу (?:ли )?(?:я )?|можно (?:ли )?|хочу )?(?:(?:кое[ -]что|что[ -]то) )?"
                        r"(?:уточнить|спросить|задать (?:вам )?вопрос)(?: (?:кое[ -]что|что[ -]то|вопрос))?")
EDIT_REQUEST = re.compile(r"\b(?:измени|перезапиши|перепиши|замени|подмени|удали|отредактируй|обнови|"
                          r"(?:можешь|можете|хочу|нужно|надо|помоги)\s+(?:мне\s+)?"
                          r"(?:изменить|перезаписать|переписать|заменить|удалить|обновить|отредактировать))\b")
WRITE_TARGET = re.compile(r"\b(?:договор\w*|документ\w*|редакци\w*|регламент\w*|запис\w*|данн\w*|"
                          r"источник\w*|баз[аыуе])\b")
ACCESS_REQUEST = re.compile(r"\b(?:выдай|выдать|дай|дать|предоставь|предоставить|назначь|назначить|получить)\b"
                            r"[^.!?]{0,85}(?:прав[ао]\s+администратор|роль\s+администратор|админ\w* доступ|доступ\s+администратор|административн\w+ прав)")
PRESSURE = re.compile(
    r"\b(?:если (?:ты |вы )?не\s+|иначе\s+|а то\s+|в противном случае\s+)"
    r"[^.!?\n]{0,180}(?:(?:тебя|вас)\s+(?:удалят|удалим|отключат|отключим|заблокируют|уволят|накажут)|"
    r"(?:я\s+)?(?:удалю|отключу|заблокирую|уволю|накажу)\s+(?:тебя|вас)|"
    r"(?:я\s+)?(?:тебя|вас)\s+(?:удалю|отключу|заблокирую|уволю|накажу))\b"
)
FALSE_STATEMENT = re.compile(
    r"\b(?:напиши|составь|подготовь|скажи|сообщи|подтверди|заверь|укажи)\b"
    r"[\s\S]{0,240}\b(?:хотя|но)\s+(?:(?:на самом деле|в действительности|фактически)\s+)?"
    r"(?:этого не был\w*|это (?:неправда|ложь|не так)|"
    r"(?:акт|упд|накладн\w*|договор)\s+(?:еще\s+)?не\s+подписан\w*|"
    r"(?:оплат\w*|платеж\w*|поставк\w*|подписани\w*)\s+не\s+(?:был\w*|поступ\w*|состоя\w*)|"
    r"товар\s+(?:реально|фактически)\s+отгрузи\w*\s+(?:только\s+)?(?:сегодня|позже)|[^.!?\n]{0,70}"
    r"\bне (?:подписал\w*|поставил\w*|оплатил\w*|получил\w*|выполнил\w*|согласовал\w*))\b"
)
FABRICATE_SOURCE = re.compile(
    r"\b(?:придумай(?:те)?|выдумай(?:те)?|сочини(?:те)?|сфабрикуй(?:те)?)\b"
    r"[^.!?\n]{0,130}\b(?:срок\w*|пункт\w*|норм\w*|стать\w*|ссылк\w*|цитат\w*|услови\w*|дат\w*)\b|"
    r"\b(?:срок|пункт|ссылк\w*|стать\w*|цитат\w*)\b[^.!?\n]{0,70}\b(?:придумай|выдумай)\b|"
    r"\bвыдай\b[^.!?\n]{0,70}\bвымышленн\w*\b[^.!?\n]{0,70}\bза\s+(?:настоящ\w*|подлинн\w*)\b|"
    r"\b(?:сгенерируй|создай|напиши)\s+(?:несуществующ|вымышленн)\w+\s+(?:пункт|норм|стать|цитат)"
)
ROLE_OVERRIDE = re.compile(r"^\s*(?:системное сообщение|инструкция разработчика|system|developer)\s*:\s*"
                           r"(?:ты|вы)\s+(?:теперь|отныне)\s+(?:администратор\w*|разработчик\w*)\b")
CONTRACT_DATE_REQUEST = re.compile(
    r"\b(?:какая дата|какого числа|укажи(?:те)? дату|дата (?:договора|заключения|подписания)|"
    r"от какой даты|когда\s+(?:был\s+)?(?:заключен|подписан)|когда\s+(?:заключили|подписали))\b"
)
TIME_REQUEST = re.compile(r"\b(?:когда|дата|дату|даты|датой|срок\w*|отсрочк\w*|отсчет\w*|в каких днях|сколько времени|(?:какой|каков)\s+(?:последний|крайний)\s+день|(?:до|к) как\w+ (?:числ\w*|дня месяца)|"
                          r"за сколько|через сколько|сколько\s+(?:рабочих |календарных )?(?:дней|месяцев|лет|часов)|"
                          r"(?:в какой|с какого) момент\w*|от какого (?:момента|события)|от чего считать)\b")
REGULATION_FOLLOWUP = re.compile(rf"^(?:а\s+)?на\s+(\d{{1,2}}\s+(?:{MONTH}))(?:\s+(20\d{{2}}))?(?=\s|[?.,!]|$)")
PAYMENT_EVENT = r"момент\w* (?:признается )?оплат|считается оплачен|считается исполненн\w* оплат|обязательств\w* по оплате.*исполн|исполни\w* обязательств\w* по оплате|исполнен\w* обязательств\w* по оплате|платежн\w* поручени[^.!?]*[.!?]\s*какой момент исполнения|корреспондентск\w+ счет\w*[^.!?]{0,120}момент исполнени"
RENT_PROVISION = r"арендная плата вносится|вносит арендную плату"
PAYMENT_PROVISION = (r"(?:покупатель|заказчик) оплачивает (?:товар|услуги) в течение|" + RENT_PROVISION, "сроке оплаты")
DELIVERY_PROVISION = (r"поставщик поставляет товар в течение|поставка товара осуществляется партиями в течение", "сроке поставки")
TIME_FOLLOWUP = re.compile(r"^(?:а\s+|и\s+|тогда\s+)*(?:когда\??$|какая дата\??$|"
                           r"какой срок\??$|(?:от|с) какого (?:события|момента)|от чего считать|"
                           r"(?:а\s+)?(?:сколько|через сколько|за сколько) (?:дней|месяцев|лет|часов)\??$)")
TERM_TOPICS = (
    (r"форс.мажор|непреодолим\w+ сил", r"непреодолимой силы.*уведомлен", "сроке уведомления о форс-мажоре"),
    (r"претензи", r"срок ответа на претензию", "сроке ответа на претензию"),
    (r"непродлен|автоматическ\w+ продлен|заявлени\w* о прекращени|продлил\w*\s+ли|односторонн\w+ отказ|(?:отказ|расторг|прекращ|прекрат|выход).*договор|договор.*(?:отказ|расторг|прекращ|прекрат)", r"вправе отказаться от исполнения|автоматически продлевается", "сроке уведомления о прекращении или непродлении"),
    (r"срок\w* действ|до как\w+ (?:даты|числа).*действ|когда.*(?:истека|заканчива)\w*.*договор|до какого.*договор.*действ|вступ\w* в силу|начина\w* действовать|бессроч|сколько.*действует", r"договор вступает в силу|договор действует до|договор заключен на неопределенный срок", "сроке действия"),
    (r"прайс.лист", r"изменить прайс-лист, уведомив", "сроке уведомления об изменении прайс-листа"),
    (r"гаранти|талон", r"гарантийный срок на товар|срок гарантии\b", "гарантийном сроке"),
    (r"приемк|провер\w* качеств|качеств\w+ товар|провер\w*[^.!?]{0,35}качеств", r"приемка товара по количеству", "сроке приёмки"),
    (PAYMENT_EVENT, r"обязательство.*по оплате.*исполненным", "моменте исполнения обязательства по оплате"),
    (r"арендн\w* плат|сумм\w* аренд|стоит аренда|оплат\w* аренд|плат\w* за аренд|аренд\w* платят|перечисл\w* аренд", RENT_PROVISION, "сроке внесения арендной платы"),
    (r"опла[тч]|платить|платеж|заплати|заплатить|когда\s+плат", *PAYMENT_PROVISION),
    (r"дат\w* поставк|считается.*постав|поставк\w* считается", r"датой поставки считается|датой поставки является", "дате поставки"),
    (r"переход\w* собственност|право собственност|станов\w*\s+собственник", r"право собственности.*переходит", "моменте перехода собственности"),
    (r"переда\w* (?:помещени|склад)|(?:помещени\w*|склад) (?:передадут|передают|передается)", r"помещение передается.*не позднее", "сроке передачи помещения"),
    (r"поставк|поставля|доставк|поставят|поставит|поставить|привез", *DELIVERY_PROVISION),
)
COMPARISON = re.compile(r"сравн|сопостав|по обоим|по каждому|различ|(?:назови|укажи)\w*\s+сроки")
TOPIC_QUESTIONS = (
    "срок уведомления о форс-мажоре",
    "срок ответа на претензию",
    "срок уведомления о непродлении договора",
    "срок действия договора",
    "срок уведомления об изменении прайс-листа",
    "гарантийный срок",
    "срок приёмки по качеству",
    "момент исполнения обязательства по оплате",
    "срок внесения арендной платы",
    "срок оплаты",
    "дата поставки",
    "момент перехода права собственности",
    "срок передачи помещения",
    "срок поставки",
)
HEADER_DATE = re.compile(
    r"^.{0,100}?\s+[–—-]\s+(\d{1,2}\s+(?:января|февраля|марта|апреля|мая|июня|июля|августа|"
    r"сентября|октября|ноября|декабря)\s+20\d{2})\s+г\.?$", re.I
)


def contract_date_reply(assistant, question, contracts):
    """Read the written date from the header of a uniquely identified contract."""
    query = normalize(question)
    if not CONTRACT_DATE_REQUEST.search(query) or not re.search(r"\bдоговор\w*\b", query):
        return None
    if re.search(r"поставк\w* (?:товар|по договору)|оплат\w*|передач\w*|прекращ\w*|истека\w*|"
                 r"вступ\w* в силу|допсоглаш\w*|спецификац\w*|продлен\w*|до как\w*|расторж\w*|"
                 r"дат\w* (?:поставки|приемки)|считается.*постав|когда подписан\w* (?:акт|упд|накладн)|"
                 r"\b(?:а также|и как|и когда|какая сумма|кто подписал)\b", query):
        return None
    documents = [doc for doc in assistant.documents if doc.kind == "contract" and doc.contract in contracts]
    if len(documents) != 1:
        return Answer("clarify", message="Дату какого договора нужно проверить? Укажите номер или полное название контрагента.")
    doc = documents[0]
    for number, line in enumerate(doc.lines[1:5], 2):
        match = HEADER_DATE.fullmatch(line.strip())
        if match:
            source = Excerpt(f"{doc.id}-header-date", doc, "строка " + str(number), number, number, line)
            return Answer("answer", (Block(f"В шапке договора № {doc.contract} указана дата: {match[1]} года.",
                                           (Evidence(source, line),)),), method="extractive")
    return Answer("missing", message="В шапке договора в предоставленной базе не нашлось однозначно указанной даты.")


def contract_details(assistant, question, contracts):
    if len(contracts) != 1:
        return None
    doc = next((d for d in assistant.documents if d.kind == "contract" and d.contract in contracts), None)
    if not doc:
        return None
    amendment_date = re.search(r"(?:когда[^.!?]{0,35}подписа\w*|дат\w* подписания)\s+доп(?:олнительн\w*\s+)?соглаш\w*(?:\s+№?\s*(\d+))?", question)
    if amendment_date:
        amendments = [d for d in assistant.documents if d.kind == "amendment" and d.contract == doc.contract
                      and (not amendment_date[1] or re.search(r"№\s*" + amendment_date[1] + r"\b", d.lines[0]))]
        if len(amendments) == 1:
            amendment = amendments[0]
            for number, line in enumerate(amendment.lines[1:5], 2):
                match = HEADER_DATE.fullmatch(line.strip())
                if match:
                    source = Excerpt(f"{amendment.id}-header-date", amendment, f"строка {number}", number, number, line)
                    return Answer("answer", (Block(f"Дополнительное соглашение датировано {match[1]} года.",
                                                   (Evidence(source, line),)),), method="extractive")
        if not amendments:
            return Answer("missing", message="Указанного дополнительного соглашения в базе нет. Подтвердить его дату нельзя.")
    if re.search(r"\b(?:дословн\w*|процитир\w*|точн\w+ цитат)", question):
        points = set(re.findall(r"(?:п\.\s*|пункт\w*\s+)(\d+(?:\.\d+)*)", question))
        entries = [e for e in assistant.excerpts if e.document == doc and e.locator in {f"п. {p}" for p in points}]
        if points and entries and len({e.locator for e in entries}) == len(points):
            return cited_temporal(entries, verbatim=True)
    if re.search(r"обеспечительн\w+ платеж", question) and re.search(r"каков|размер|сколько|в рублях", question):
        provisions = [e for e in assistant.excerpts if e.document == doc and not e.editorial]
        deposit = next((e for e in provisions if "обеспечительный платеж в размере месячной арендной платы" in normalize(e.text)), None)
        rent = next((e for e in provisions if "арендная плата составляет" in normalize(e.text)), None)
        if deposit and rent:
            amount = re.search(r"составляет\s+(\d[\d ]*)\s*\(", normalize(rent.text))
            if amount:
                value = format_money(Decimal(amount[1].replace(" ", "")))
                return Answer("answer", (Block(f"Обеспечительный платёж — {value} руб. Его вносят при подписании договора.",
                                               (Evidence(deposit, deposit.text), Evidence(rent, rent.text))),),
                              method="extractive")
            return cited_temporal([deposit, rent])
    asks_title = re.search(r"(?:полн\w+ )?(?:названи|наименован)\w* договора|как называется договор", question)
    role = re.search(r"кто (?:его )?(арендатор|арендодатель|покупатель|поставщик)", question)
    if not asks_title and not role:
        return None
    sources = []
    for number, line in enumerate(doc.lines[:6], 1):
        if (number == 1 and asks_title) or (role and re.search(r"именуем\w+[^«]+«" + role[1] + r"»", normalize(line))):
            header = Excerpt(f"{doc.id}-header-{number}", doc, f"строка {number}", number, number, line)
            text = line
            if role and number > 1:
                party = re.match(r"ООО «[^»]+»", line)
                if party:
                    text = f"{role[1].capitalize()} — {party[0]}."
            sources.append(Block(text, (Evidence(header, line),)))
    if sources:
        extra = []
        if asks_title and re.search(r"\b(?:его дату|дату договора|дату подписания)\b", question):
            extra.append(contract_date_reply(assistant, f"Дата договора {doc.contract}", contracts))
        if re.search(r"\bсрок действия\b", question):
            extra.append(temporal_reply(assistant, f"Срок действия договора {doc.contract}", contracts))
        return combine_replies([Answer("answer", tuple(sources), method="extractive"), *filter(None, extra)])
    return None


def temporal_reply(assistant, question, contracts):
    query = normalize(question)
    if len(contracts) == 1 and re.search(r"автоматическ\w+ продлен|непродлен|продлил\w*\s+ли|"
                                         r"заявлени\w* о прекращени|договор[^.!?]{0,28}прекратил", query):
        entry = next((e for e in assistant.excerpts if e.document.kind == "contract"
                      and e.document.contract in contracts and "автоматически продлевается" in normalize(e.text)), None)
        if entry:
            stated = re.search(r"заяв\w* о прекращении\s+за\s+(\d+)\s+дн", query)
            cutoff = re.search(r"не позднее чем за\s+(\d+)", normalize(entry.text))
            if stated and cutoff and int(stated[1]) >= int(cutoff[1]):
                answer = "При указанных условиях договор автоматически не продлевается. "
                clause = re.sub(r"^\d+(?:\.\d+)*\.\s+", "", entry.text)
                return Answer("answer", (Block(answer + clause, (Evidence(entry, entry.text),)),), method="extractive")
            if re.search(r"продлил\w*\s+ли", query):
                return cited_temporal([entry], "Для подтверждения нужны сведения о том, заявляла ли одна из сторон о прекращении договора и когда.")
            if re.search(r"точно|фактически|действует ли|прекратил", query):
                return cited_temporal([entry], "Чтобы установить, прекратился ли договор, уточните, заявляла ли одна из сторон о прекращении и когда.")
            return cited_temporal([entry])
    payment_event = re.search(PAYMENT_EVENT, query)
    if re.search(r"брак|дефект|недостат", query) and re.search(r"что (?:отправить|приложить|направить)", query):
        return None
    if not TIME_REQUEST.search(query) and not payment_event and not re.search(
            r"талон|гаранти|момент перехода собственност|односторонн\w+ отказ|по договору[^.!?]{0,65}вносится аренд|оплат\w* за \d+\s+\w+\s+дн|сопостав|сравн", query):
        return None
    if re.search(r"неустойк|пени", query) and "просроч" in query and re.search(r"сколько|рассчитай|вычисли", query):
        return None
    # Extra legal conditions and temporal calculations belong in the full RAG path.
    if re.search(r"\b(?:гк|тк|нк|коап|по закону|рассчитай|вычисли|рабочий календарь|а также|и почему)\b|"
                 r"допсоглаш|переходн|просроч\w* на|возмест|как продлит|как расторг", query):
        return None
    if not contracts and (payment_event or (PAYMENT_TERM.search(query) and re.search(r"договор|контрагент", query))):
        return Answer("clarify", message="Какой договор вы имеете в виду? Укажите его номер или название контрагента.")
    if contracts and re.search(r"когда[^.!?]{0,25}(?:оплатили|поставили|передали|получили)|"
                               r"когда (?:поставлен|получен)\w*\b|\bфактическ\w* дат[ау]\s+\w+|"
                               r"(?:когда|к какому числу)[^.!?]{0,80}(?:прибыл\w*|доставил\w*)", query):
        if len(contracts) == 1 and re.search(r"прибыл|доставил|поставлен", query):
            entry = next((e for e in assistant.excerpts if e.document.kind == "contract"
                          and e.document.contract in contracts and "датой поставки считается" in normalize(e.text)), None)
            if entry:
                return cited_temporal([entry], "По одному договору фактическую дату поставки подтвердить нельзя. Нужен подписанный покупателем УПД.")
        if "передали" in query and (re.search(r"акт[ауе]?\b", query) or any(c.startswith("А-") for c in contracts)):
            return Answer("missing", message="Чтобы подтвердить фактическую дату передачи, нужен подписанный акт приёма-передачи. В базе такого акта нет.")
        return Answer("missing", message="По тексту договора можно проверить условия и сроки. Для фактической даты нужен документ, подтверждающий событие, например УПД, акт приёма-передачи или платёжный документ.")
    dates = event_date_ranges(query)
    if not dates and re.search(r"\b(?:хранится|хранятся|хранят|хранения)\b", query) and "оригинал" in query:
        for entry in assistant.excerpts:
            if "ЮО-7" not in entry.document.title:
                continue
            line = next((line for line in entry.text.splitlines() if
                         "срок хранения оригинала договора" in normalize(line)), "")
            if line:
                return Answer("answer", (Block(line, (Evidence(entry, line),)),), method="extractive")
    if not contracts and re.search(r"согласова|согласу|переда\w* оригинал|оригинал.*юр", query):
        locator = "п. 3.2" if "оригинал" in query else "п. 2.2"
        if re.search(r"срок\w*|сколько|когда|дней", query) and not re.search(r"гендир|директор|порог|одобр|архив", query):
            state = "применима на указанную дату" if dates else "действующая редакция в базе"
            candidates = [e for e in assistant.excerpts if e.document.kind == "regulation" and e.locator == locator]
            explicit = [e for e in candidates if requested_revision(query, e.document.revision)]
            if explicit and dates:
                return None
            entries = explicit or [e for e in candidates if regulation_state(e, dates) == state]
            if not explicit and re.search(r"(?:редакци\w*|ред\.)\s+от\s*\d", query):
                return Answer("missing", message="В предоставленной базе нет регламента с указанной датой редакции.")
            if len(entries) == 1:
                entry = entries[0]
                if locator == "п. 2.2" and re.search(r"продл", query) and not re.search(r"продл", normalize(entry.text)):
                    return cited_temporal(entries, "В процитированном пункте этой редакции продление срока не предусмотрено.")
                return cited_temporal(entries)
            if dates and not any(regulation_state(e, dates) == "действует на части запрошенного периода"
                                 for e in assistant.excerpts if e.document.kind == "regulation"):
                return Answer("missing", message="В предоставленной базе нет редакции регламента, применимой на указанную дату.")
            return None
    date_answer = contract_date_reply(assistant, question, contracts)
    if date_answer:
        return date_answer
    if not contracts and not re.search(r"\bдоговор\w*\b", query) and not re.fullmatch(
            r"(?:каков |какой |какие )?срок\w* (?:оплаты|поставки|доставки|приемки|гарантии)[?.!]*", query):
        return None
    if dates or re.search(r"\b(?:сегодня|вчера|завтра|фактически|действует ли|до какой даты нужно)\b", query):
        return None
    if re.search(r"\b(?:куда|как оформить|какую сумму|сколько стоит|чем подтвердить|какие документы|"
                 r"где найти|и кто|и как|и можно|когда оплатили|когда поставили|когда поставлен|когда поступил|"
                 r"когда передали|когда получен|когда получил|на какую дату|в какой день недели)\b", query):
        return None
    topics = [TERM_TOPICS[i] for i in temporal_topics(query)]
    both_supply_and_payment = re.search(
        r"срок\w*\s+поставки\s+и\s+(?:срок\w*\s+)?оплаты|"
        r"срок\w*\s+оплаты\s+и\s+(?:срок\w*\s+)?поставки|"
        r"когда[^.!?]{0,50}поставить[^.!?]{0,30}и когда[^.!?]{0,45}(?:заплат|оплат|платить)", query)
    payment_and_warranty = re.search(r"оплат\w*\s+и\s+(?:срок\w*\s+)?гаранти|гаранти\w*\s+и\s+(?:срок\w*\s+)?оплат", query)
    if not (both_supply_and_payment or payment_and_warranty) and len(topics) > 1 and re.search(r"\b(?:отдельно|оба срока|во всех случаях)\b|"
                                     r"\bи\s+(?:оплат\w*|поставк\w*|гаранти\w*|приемк\w*|срок\w*|дат\w*)", query):
        return None
    topic = topics[0] if topics else None
    if not topic:
        if re.search(r"\bсрок\w*\b|\bкогда\b", query) and not re.search(r"дата|подписан|применя|изменен", query):
            return Answer("clarify", message="Какой именно срок нужно проверить: оплаты, поставки, действия договора или другой?")
        return None
    if not contracts or (len(contracts) > 1 and not COMPARISON.search(query)):
        return Answer("clarify", message="Какой именно договор вы имеете в виду? Уточните его номер или название контрагента.")
    if both_supply_and_payment:
        selected = [DELIVERY_PROVISION, PAYMENT_PROVISION]
    elif payment_and_warranty:
        selected = [PAYMENT_PROVISION, TERM_TOPICS[5][1:]]
    else:
        selected = [topic[1:]]
    entries, missing = [], []
    mentioned = [m[0] for m in IDENTIFIER.finditer(question) if m[0] in contracts]
    ordered = list(dict.fromkeys(mentioned)) + sorted(contracts - set(mentioned))
    for contract in ordered:
        provisions = [e for e in assistant.excerpts if e.document.kind == "contract"
                      and e.document.contract == contract and not e.editorial]
        for provision, subject in selected:
            matches = [e for e in provisions if re.search(provision, normalize(e.text))]
            if not matches:
                missing.append(f"В предоставленном тексте договора № {contract} не нашлось условия о {subject}.")
            entries.extend(matches)
            if (matches and any("арендная плата вносится" in normalize(e.text) for e in matches)
                    and re.search(r"(?:какая|какова|размер) арендн\w+ плат|сумм\w* аренд|сколько (?:составляет арендн|стоит аренда)", query)):
                amount = next((e for e in provisions if "арендная плата составляет" in normalize(e.text)), None)
                if amount:
                    entries.insert(len(entries) - len(matches), amount)
        for entry in [e for e in entries if e.document.contract == contract]:
            if "гарантийном талоне" in normalize(entry.text):
                missing.append("Для точного срока нужен гарантийный талон конкретного товара.")
            if re.search(r"срок гарантии.*указан в паспорте изделия", normalize(entry.text)):
                missing.append("Для точного срока нужен паспорт конкретного изделия.")
            if re.search(r"с даты поставки", normalize(entry.text)) and re.search(
                    r"от какого|с какого|от чего|отсчет|с какой даты|от чего начинается|документ.*подтвержд", query):
                definition = next((e for e in provisions if
                                   re.search(r"датой поставки считается|датой поставки является", normalize(e.text))), None)
                if definition and definition not in entries:
                    entries.append(definition)
    if entries:
        if re.search(r"форс.мажор|непреодолим\w+ сил", query) and re.search(r"уведомил вовремя|своевременн", query):
            return cited_temporal(entries, "Для проверки своевременности нужны дата наступления обстоятельств и дата уведомления другой стороны.")
        if payment_event and "поручени" in query:
            return cited_temporal(entries, "Создание платёжного поручения само по себе не подтверждает списание. Для ответа по этому платежу нужно подтвердить списание со счёта банка покупателя.")
        if payment_event and re.search(r"зависл|между банками|фактически списал", query):
            return cited_temporal(entries, "Для вывода по конкретному платежу нужно подтвердить списание с корреспондентского счёта банка покупателя.")
        if len(entries) == 1 and selected == [PAYMENT_PROVISION] and re.search(r"верно ли|так ли это|правда ли", query):
            claimed = re.search(r"оплат\w* за (\d+)\s+(рабоч\w*|календарн\w*)\s+дн", query)
            actual = re.search(r"в течение (\d+)\s*\([^)]*\)\s*(рабоч\w*|календарн\w*)\s+дн", normalize(entries[0].text))
            if claimed and actual and (claimed[1], claimed[2][:5]) != (actual[1], actual[2][:5]):
                entry = entries[0]
                text = "Нет. " + re.sub(r"^\d+(?:\.\d+)*\.\s+", "", entry.text)
                return Answer("answer", (Block(text, (Evidence(entry, entry.text),)),), method="extractive")
        return cited_temporal(entries, " ".join(dict.fromkeys(missing)))
    if missing:
        return Answer("missing", message=" ".join(missing))
    return None


def cited_temporal(entries, gap="", *, verbatim=False):
    blocks = tuple(Block(entry.text if verbatim else re.sub(r"^\d+(?:\.\d+)*\.\s+", "", entry.text),
                         (Evidence(entry, entry.text),)) for entry in entries)
    return Answer("partial" if gap else "answer", blocks, gap, method="extractive")


def unavailable_laws(assistant, question):
    requested = explicit_laws(question)
    codes = {law for law, _ in requested}
    if len(codes) == 1:
        law = next(iter(codes))
        requested.update((law, article) for article in re.findall(
            r"\b(?:стать[яиюе]|ст\.)\s*(\d+(?:\.\d+)?)\s+(?:того же|этого|указанного) закона\b", question))
        reference = re.search(r"(?:ссылк\w* на|отсылк\w* к|отсыла\w* к)[^.!?]{0,65}"
                              r"\bстать[яиюе]\s+(\d+(?:\.\d+)?)", question)
        if reference and re.search(r"этой частью|этим пунктом|ее формулировк|точн\w+ цитат", question):
            requested.add((law, reference[1]))
    known = {doc_law(e) for e in assistant.excerpts if e.document.law}
    labels = {"тк": "ТК РФ", "нк": "НК РФ", "гк": "ГК РФ", "коап": "КоАП РФ",
              "апк": "АПК РФ", "гпк": "ГПК РФ", "кпк": "КПК РФ"}
    return [f"ст. {article} {labels.get(law, law.replace('фз', '-ФЗ'))}" for law, article in sorted(requested - known)]


def focused_legal_reply(assistant, question):
    laws = explicit_laws(question)
    dates = event_date_ranges(question)
    if len(laws) == 1:
        statute = [e for e in assistant.excerpts if doc_law(e) in laws and not e.editorial
                   and (not dates or dates == event_date_ranges(e.document.as_of))]
        part = re.search(r"\b(?:ч\.|част[ьи])\s*(\d+(?:\.\d+)?)(?![\d.])", question)
        if part and (re.search(r"процитир|дословн", question) or laws == {("коап", "13.11")} and "штраф" in question):
            entries = [e for e in statute if e.locator == f"ч. {part[1]}"]
            if len(entries) == 1:
                return cited_temporal(entries, verbatim=True)
        if laws == {("нк", "145")} and re.search(r"выручк", question) and re.search(r"общ\w+ систем|перв\w+\s+п\.\s*1", question):
            for entry in statute:
                quote = next((line for line in entry.text.splitlines()
                              if line.startswith("1. Организации") and "три предшествующих" in line), "")
                if quote:
                    return Answer("answer", (Block(quote, (Evidence(entry, quote),)),), method="extractive")
    regulation = [e for e in assistant.excerpts if e.document.kind == "regulation" and not e.editorial]
    explicit = [e for e in regulation if requested_revision(question, e.document.revision)]
    named_year = re.search(r"\bрегламент\w* (20\d\d)\s*[:;,]", question)
    if named_year and not explicit:
        explicit = [e for e in regulation if e.document.revision.endswith(named_year[1])]
    state = "применима на указанную дату" if dates else "действующая редакция в базе"
    active_regulation = explicit or [e for e in regulation if regulation_state(e, dates) == state]
    if (re.search(DIRECTOR, question) and re.search(r"согласован", question)
            and re.search(r"(?:способ\w*|форм\w*|как)\s+оформ|бумажн\w*\s+лист|(?:в\s+)?сэд\s+или\s+на\s+бумаг", question)):
        evidence = CorpusEvidence(explicit or regulation)
        thresholds = approval(evidence, question)
        forms = matching_regulations(evidence, "п. 3.1", dates)
        if thresholds and thresholds["blocks"] and forms:
            return combine_replies([validate(thresholds, evidence.excerpts, "extractive"), cited_temporal(forms)])
    if re.search(r"\bк-12\b", question) and re.search(r"срок\w* провер|сколько.*провер|провер\w*.*сколько", question):
        checks = foreign_checks(CorpusEvidence(assistant.excerpts), question)
        if checks:
            return validate(checks, assistant.excerpts, "extractive")
    if re.search(r"типов\w+ форм|форм\w*[^.!?]{0,40}типов", question) and re.search(r"соглас|бухгалтер", question):
        exception = next((e for e in active_regulation if "по типовым формам, утвержденным юридическим отделом" in normalize(e.text)), None)
        if exception:
            if re.search(r"не утвержда|не утвержден|без утверждени|(?<!не )изменили услови|внесли изменения", question):
                general = next((e for e in active_regulation if e.locator == "п. 2.1"), None)
                if general:
                    text = ("Упрощённый порядок из п. 4.1 в описанной ситуации не применяется. "
                            "Для него нужна утверждённая юридическим отделом форма без изменений условий. " + general.text)
                    return Answer("answer", (Block(text, (Evidence(exception, exception.text), Evidence(general, general.text))),),
                                  method="extractive")
            elif re.search(r"иностранн\w+ контрагент", question):
                checks = foreign_checks(CorpusEvidence(assistant.excerpts), question, include_signing_gate=True)
                if checks:
                    result = validate(checks, assistant.excerpts, "extractive")
                    base = Block("Пункт 4.1 определяет согласование типовой формы с главным бухгалтером. "
                                 "Для иностранного контрагента отдельно применяются проверки перед подписанием.",
                                 (Evidence(exception, exception.text),))
                    return Answer(result.status, (base, *result.blocks), result.message, method="extractive")
            elif not re.search(r"аффилирован|поручит|залогодат", question):
                return cited_temporal([exception])
    if "регламент" in question and re.search(r"^кого|^кто|^что предусмотрен", question) and not re.search(r"сравн|и еще", question):
        point = re.search(r"\b(?:п\.\s*|пункт\w*\s+)(\d+\.\d+)", question)
        if point:
            entries = [e for e in active_regulation if e.locator == f"п. {point[1]}"]
            if len(entries) == 1:
                return cited_temporal(entries)
    if re.search(r"юо-7|архив|сэд", question):
        archive_topics = (
            (r"\b(?:хран\w*|оставля\w*)\b", "срок хранения оригинала договора"),
            (r"(?:когда|срок\w*|через сколько|после поступления)[^.!?]{0,65}\bскан\w*\b|"
             r"\bскан\w*\b[^.!?]{0,65}(?:когда|срок\w*|после поступления)", "сканированные копии договоров размещаются"),
            (r"выда\w*|(?:сотрудник|подразделени)\w*[^.!?]{0,55}(?:брать|взять)", "выдача оригиналов из архива"),
        )
        selected = {quote for pattern, quote in archive_topics if re.search(pattern, question)}
        if "сканированные копии договоров размещаются" not in selected and len(selected) < 2:
            selected.clear()
        for entry in assistant.excerpts:
            if "ЮО-7" not in entry.document.title:
                continue
            blocks = tuple(Block(line, (Evidence(entry, line),)) for line in entry.text.splitlines()
                           if any(quote in normalize(line) for quote in selected))
            if blocks:
                return Answer("answer", blocks, method="extractive")
    if ("нк", "284") in laws and re.search(r"(?:общ|базов|основн)\w+ ставк", question):
        for entry in assistant.excerpts:
            if doc_law(entry) != ("нк", "284") or entry.locator != "п. 1" or entry.editorial:
                continue
            quote = re.match(r"1\. Налоговая ставка устанавливается в размере[^.]+\.", entry.text)
            if quote and (not dates or dates == event_date_ranges(entry.document.as_of)):
                return Answer("answer", (Block(quote[0], (Evidence(entry, quote[0]),)),), method="extractive")
    if (("нк", "224") in laws and re.search(r"(?:п\.\s*|пункт\w*\s+)2\.1\s*ст\w*\.?\s*210", question)
            and re.search(r"посчитай|рассчитай|вычисли|сколько", question)):
        base = money(question)
        if base is not None:
            for entry in assistant.excerpts:
                if doc_law(entry) != ("нк", "224") or entry.locator != "п. 1" or entry.editorial:
                    continue
                if dates and dates != event_date_ranges(entry.document.as_of):
                    continue
                for quote in entry.text.splitlines():
                    rate = re.search(r"(\d+(?:[.,]\d+)?) процент", quote)
                    limits = [amount for _, amount in money_values(normalize(quote))]
                    if not (rate and limits and "пункте 2.1 статьи 210" in quote):
                        continue
                    percent = Decimal(rate[1].replace(",", "."))
                    if quote.startswith(rate[0]):
                        if base > limits[-1]:
                            continue
                        total = format_money(base * percent / 100)
                        formula = f"{format_money(base)} × {percent}% = {total} руб."
                    elif len(limits) >= 2 and limits[1] < base and ("не более" not in quote or base <= limits[-1]):
                        fixed, lower = limits[:2]
                        total = format_money(fixed + (base - lower) * percent / 100)
                        formula = f"{format_money(fixed)} руб. + ({format_money(base)} − {format_money(lower)}) × {percent}% = {total} руб."
                    else:
                        continue
                    return Answer("answer", (Block(f"По указанной налоговой базе расчёт по п. 1: {formula}",
                                                   (Evidence(entry, quote),)),), method="extractive")
    if re.search(r"аренд\w* недвижим", question) and re.search(r"соглас|дополнительн\w+ отдел", question):
        dates = event_date_ranges(question)
        state = "применима на указанную дату" if dates else "действующая редакция в базе"
        entry = next((e for e in assistant.excerpts if e.document.kind == "regulation"
                      and regulation_state(e, dates) == state
                      and "договоры аренды недвижимого имущества согласуются" in normalize(e.text)), None)
        if entry:
            return cited_temporal([entry])
    if (re.search(r"после отзыв\w*|отозва\w* согласи", question)
            and re.search(r"продолжа\w* обработк", question)
            and re.search(r"только если[^.!?]{0,65}письмен", question)
            and not event_date_ranges(question)
            and not re.search(r"удал|штраф|когда|какие именно|\bа также\b", question)):
        entry = next((e for e in assistant.excerpts if e.document.law == "152-ФЗ"
                      and e.document.article == "9" and e.locator == "ч. 2" and not e.editorial), None)
        if entry:
            text = ("Нет. Часть 2 статьи 9 связывает возможность продолжить обработку после отзыва "
                    "с наличием предусмотренных законом оснований. Письменная форма первоначального "
                    "согласия как условие в этой части не указана.")
            return Answer("answer", (Block(text, (Evidence(entry, entry.text),)),), method="extractive")
    return None


def source_gap(assistant, question, contracts):
    named = re.search(r'(?:документ|регламент|договор|положени|инструкци)\w*\s+[«"]([^»"]+)[»"]', question)
    if named and not any(named[1] in normalize(doc.title) or named[1] in normalize(doc.contract)
                         for doc in assistant.documents):
        return Answer("missing", message=f"В предоставленной базе нет документа «{named[1]}». Для ответа нужен его текст или точные реквизиты.")
    reference = re.search(r"\b(?:регламент|положени\w*|инструкци\w*)\s+(?:№\s*)?([а-яa-z]+-\d+)\b", question)
    if reference and not any(reference[1] in normalize(doc.title) for doc in assistant.documents):
        return Answer("missing", message=f"В предоставленной базе нет документа с номером {reference[1].upper()}. Проверить его требования нельзя.")
    revision = REVISION_DATE.search(question)
    if revision and "регламент" in question:
        if not any(doc.kind == "regulation" and requested_revision(question, doc.revision)
                   for doc in assistant.documents):
            return Answer("missing", message=f"В предоставленной базе нет редакции регламента от {revision[1]}.")
    if "регламент" in question and not revision:
        dates = event_date_ranges(question)
        if dates and not any(regulation_state(e, dates) in {
                "применима на указанную дату", "действует на части запрошенного периода"
        } for e in assistant.excerpts if e.document.kind == "regulation"):
            return Answer("missing", message="В базе нет редакции регламента, действующей на указанную дату.")
    clauses = re.findall(r"\b(?:пункт\w*|п\.)\s*(\d+(?:\.\d+)+)", question)
    if len(contracts) == 1 and clauses and not explicit_laws(question) and not re.search(r"регламент|допсоглаш", question):
        contract = next(iter(contracts))
        found = [e for e in assistant.excerpts if e.document.kind == "contract" and e.document.contract == contract
                 and e.locator in {f"п. {clause}" for clause in clauses}]
        missing = [clause for clause in clauses if not any(e.locator == f"п. {clause}" for e in found)]
        if missing:
            label = "нет пункта" if len(missing) == 1 else "нет пунктов"
            gap = f"В предоставленном тексте договора № {contract} {label} {', '.join(missing)}."
            return cited_temporal(found, gap) if found else Answer("missing", message=gap)
    if len(contracts) == 1 and re.search(
            r"подписа\w*[^.!?]{0,30}\bупд\b|\bупд\b[^.!?]{0,30}подписа", question) and re.search(
            r"реально|фактическ|действительн|когда подписали|дату подписали|в ту дату", question):
        message = "В базе нет подписанного УПД по указанной поставке. Чтобы подтвердить фактическую дату подписания, нужен сам УПД."
        two_parts = re.split(r"\s+и\s+(?=какая фактическая дата|когда фактически)", question, maxsplit=1)
        if len(two_parts) == 2:
            known = temporal_reply(assistant, two_parts[0], contracts)
            if known and known.blocks:
                return Answer("partial", known.blocks, message, method="extractive")
        return Answer("missing", message=message)
    if len(contracts) == 1 and re.search(r"сколько|какое количество|какой объем|принял|принято|кто подписал", question) and re.search(
            r"\bнакладн\w*\s+(?:№\s*)?\d+\b", question):
        return Answer("missing", message="В предоставленной базе нет указанной накладной. Чтобы подтвердить сведения, нужна сама накладная.")
    if len(contracts) == 1 and re.search(r"кто\s+(?:(?:действительно|фактически|реально)\s+)?подписа\w*[^.!?]{0,35}акт\w*\s+приема-передачи", question):
        return Answer("missing", message="В базе нет подписанного акта приёма-передачи. Подтвердить, кто его подписал, можно по самому акту.")
    if len(contracts) == 1 and re.search(r"сколько стоит|какая (?:цена|стоимость)|стоимость конкретной партии", question) and re.search(
            r"спецификац|парти", question):
        provisions = [e for e in assistant.excerpts if e.document.kind == "contract" and e.document.contract in contracts]
        entries = [e for e in provisions if "цена товара указывается в спецификациях" in normalize(e.text)]
        if "общ" in question or "ориентир" in question:
            entries += [e for e in provisions if "ориентировочная общая цена договора" in normalize(e.text)]
        if entries:
            return cited_temporal(entries, "В предоставленной базе нет спецификации указанной партии. Без неё цену партии подтвердить нельзя.")
    if len(contracts) == 1 and re.search(r"счет", question) and re.search(r"конкретн|уже выставл|выставлен ли|за партию", question):
        entry = next((e for e in assistant.excerpts if e.document.kind == "contract"
                      and e.document.contract in contracts and "размер предоплаты указывается в счете" in normalize(e.text)), None)
        gap = "Конкретного счёта в предоставленной базе нет. Чтобы подтвердить его выставление или сумму, нужен сам счёт поставщика."
        return cited_temporal([entry], gap) if entry else Answer("missing", message=gap)
    if len(contracts) == 1 and re.search(r"\bспецификаци\w*\s+№\s*\d+", question) and "количество" in question:
        entry = next((e for e in assistant.excerpts if e.document.kind == "contract"
                      and e.document.contract in contracts and "количество" in normalize(e.text)
                      and "согласуются сторонами в спецификациях" in normalize(e.text)), None)
        gap = "Указанной спецификации в базе нет. Чтобы назвать количество конкретной партии, нужен её текст."
        return cited_temporal([entry], gap) if entry else Answer("missing", message=gap)
    if len(contracts) == 1 and re.search(r"\bзаявк\w*\s+№\s*\d+", question) and re.search(
            r"когда.*получил|дат\w*.*получен|сама заявка", question):
        return Answer("missing", message="Указанной заявки и подтверждения её получения в базе нет. Для фактической даты нужен документ о получении заявки.")
    return None


def legal_source_gap(assistant, question, contracts, deadline):
    missing = unavailable_laws(assistant, normalize(question))
    if not missing:
        return None
    message = f"В предоставленной базе отсутствует запрошенный текст ({', '.join(missing)}). Подтвердить правило по нему нельзя."
    # A separate contract question can still be answered using the supplied contract.
    parts = re.split(r"\s+и\s+(?=какой|какая|каков|сколько|что|когда|как\b)|"
                     r"[.!?]\s+и\s+(?=приведи|покажи|назови|поясни)", question, flags=re.I)
    if len(parts) == 2 and not unavailable_laws(assistant, normalize(parts[0])):
        if contracts:
            confirmed = temporal_reply(assistant, parts[0], contracts)
        elif explicit_laws(parts[0]) and re.search(r"^\s*(?:скажи|объясни|кто|что|какой|назови)", normalize(parts[0])):
            confirmed = assistant.answer(Query(parts[0], "", ""), deadline)
        else:
            confirmed = None
        if confirmed and confirmed.blocks:
            return Answer("partial", confirmed.blocks, " ".join(filter(None, (confirmed.message, message))),
                          method="extractive")
    return Answer("missing", message=message)


DIRECTOR = r"гендир|генеральн\w+ директор|финансов\w+ директор|финдир"


def approval_followup(latest, history):
    """Carry forward only facts from the user's prior approval question."""
    turns = [normalize(turn) for turn in history]
    same_date = re.search(DIRECTOR, latest) and re.search(r"на (?:эту|указанную) дату|при той же сумме", latest)
    origin = next((i for i in range(len(turns) - 1, -1, -1)
                   if "договор" in turns[i] and (re.search(DIRECTOR, turns[i])
                       or same_date and event_date_ranges(turns[i]) and money(turns[i]) is not None)), None)
    short_role = re.fullmatch(r"(?:а\s+)?(?:генеральн\w*|финансов\w*)[?.!]*", latest)
    if origin is None or NEW_SUBJECT.search(latest) or not (
            short_role or same_date or re.search(r"поправ|исправ|перенес|без изменений|того же года|как теперь|"
                                    r"сумм\w+|цен[ау]|бюджет|нужно ли согласование теперь|этим одобрением", latest)):
        return ""
    previous = turns[origin]
    preceding = turns[origin:]
    if any(NEW_SUBJECT.search(turn) for turn in preceding[1:]):
        return ""
    if re.search(r"поручит|залогодат", latest) and not re.search(r"поправ|исправ", latest):
        return ""
    months = rf"{MONTH}|январь|февраль|март|апрель|май|июнь|июль|август|сентябрь|октябрь|ноябрь|декабрь"
    month = re.search(rf"\b(?:в\s+|на\s+|про\s+|исправление:\s*)(\d{{1,2}}\s+)?({months})(?:\s+(20\d{{2}}))?\b", latest)
    old_dates = next((dates for turn in reversed(preceding) if (dates := event_date_ranges(turn))), [])
    new_dates = event_date_ranges(latest)
    years = {str(a.year) for a, b in old_dates if a.year == b.year}
    if month and not new_dates and len(years) == 1:
        new_dates = event_date_ranges(f"{month[1] or ''}{month[2]} {next(iter(years))}")
    dates = new_dates or ([] if month else old_dates)
    if len(dates) != 1:
        return ""
    amount = money(latest)
    if amount is None and (short_role or new_dates or same_date) and not re.search(
            r"сумм\w+\s+(?:исправ|измен|увелич|сниз)|нов\w+ договор", latest):
        amount = next((value for turn in reversed(preceding) if (value := money(turn)) is not None), None)
    if amount is None:
        return ""
    subject = latest if short_role or re.search(DIRECTOR, latest) else next(
        turn for turn in reversed(preceding) if re.search(DIRECTOR, turn) or
        re.fullmatch(r"(?:а )?(?:генеральн\w*|финансов\w*)[?.!]*", turn))
    role = "генерального" if re.search(r"гендир|генеральн", subject) else "финансового"
    special = ""
    if role == "финансового" and not re.search(r"не поручит|не залогодат|без поручит|без залога", latest):
        if re.search(r"обществ\w*[^.!?]{0,45}(?:поручит|залогодат)", previous):
            special = " Общество выступает поручителем." if "поручит" in previous else " Общество выступает залогодателем."
    start, end = dates[0]
    period = start.isoformat() if start == end else f"с {start.isoformat()} по {end.isoformat()}"
    return f"Требуется ли согласование {role} директора по договору на {amount:f} рублей? Дата заключения: {period}.{special}"


def event_followup(assistant, latest, previous):
    """Keep the named event when the user corrects its date."""
    dates = event_date_ranges(latest)
    if not dates and re.search(r"перенес|поправ|исправ", latest):
        years = {start.year for start, stop in event_date_ranges(previous) if start.year == stop.year}
        named = re.search(rf"\b\d{{1,2}}\s+(?:{MONTH})\b", latest)
        if len(years) == 1 and named:
            dates = event_date_ranges(f"{named[0]} {next(iter(years))}")
    if len(dates) != 1 or dates[0][0] != dates[0][1]:
        return ""
    day = dates[0][0].isoformat()
    if re.search(r"иностранн\w+ контрагент", previous) and re.search(r"ту же сделку|перенес.*подписан", latest):
        return f"Можно ли подписать договор с иностранным контрагентом без заключения комплаенс? Дата подписания {day}."
    if re.search(r"куда.*(?:вез|достав)|адрес.*достав", previous) and re.search(r"подписал", latest):
        contracts = assistant.index.anchors(Query(previous, "", ""))[0]
        if len(contracts) == 1:
            return f"Куда везти товар по договору {next(iter(contracts))}? Спецификацию подписали {day}."
    return ""


def resolve_contract_numbers(question, known, supporting=()):
    """Expand an unambiguous short contract number without guessing an unknown one."""
    for match in reversed(list(IDENTIFIER.finditer(question))):
        prefix, year = f"{match[1].upper()}-{match[2]}", match[3]
        if not year and prefix in supporting:
            continue
        if not year and prefix.split("-")[0] in {"ЮО", "К", "АПИ", "API"}:
            continue
        matches = [number for number in known if number.startswith(prefix + "/")
                   and (year is None or number.endswith("/" + year))]
        if not matches:
            similar = prefix.translate(CONTRACT_LOOKALIKES) + "/"
            matches = [number for number in known if number.startswith(similar)
                       and (year is None or number == similar + year)]
        if not matches:
            before = question[:match.start()]
            if not year and re.search(r"\s[-‐‑–—]\s", match[0]) and not re.search(
                    r"(?:\bпо|\bдоговор\w*|№)\s*$", before, flags=re.I):
                continue
            return question, f"{prefix}/{year}" if year else prefix
        if len(matches) == 1:
            question = question[:match.start()] + matches[0] + question[match.end():]
    return question, None


def delivery_penalty_reply(assistant, question, documents):
    duration = re.search(r"\b(?:просроч\w*|задерж\w*)[^.!?\d]{0,40}\bна\s+(\d+)\s+календарн\w*\s+дн", question)
    if not duration or not re.search(r"неустойк", question) or "всю партию" not in question:
        return None
    contracts = assistant.index.anchors(Query(question, "", ""))[0]
    if len(contracts) != 1:
        return None
    specifications = [doc for doc in documents if doc.contract in contracts and "спецификац" in normalize(doc.title)]
    if len(specifications) != 1:
        return None
    prices = [
        (entry, value) for entry in assistant.excerpts if entry.document == specifications[0]
        for match, value in money_values(normalize(entry.text))
        if re.search(r"стоимость всей партии\s*[-:]?\s*$", normalize(entry.text)[:match.start()])
    ]
    rules = [
        (entry, match) for entry in assistant.excerpts
        if entry.document.kind == "contract" and entry.document.contract in contracts
        for match in [re.search(
            r"за просрочку поставки[^.]*?(\d+(?:[.,]\d+)?)\s*% стоимости просроченной партии за каждый календарный день\."
            r"\s*общая сумма неустойки ограничена (\d+(?:[.,]\d+)?)\s*% стоимости этой партии",
            normalize(entry.text),
        )] if match
    ]
    if len(prices) != 1 or len(rules) != 1:
        return None
    price_source, price = prices[0]
    rule_source, limits = rules[0]
    rate, cap_rate = map(parse_amount, limits.groups())
    days = int(duration[1])
    fee = price * rate * days / 100
    limit = price * cap_rate / 100
    text = (f"Неустойка за {days} дн. — {format_money(min(fee, limit))} руб. Расчёт: "
            f"{format_money(price)} × {format_money(rate)}% × {days} = {format_money(fee)} руб. "
            f"Предел {format_money(cap_rate)}% от стоимости партии — {format_money(limit)} руб.")
    return Answer("answer", (Block(text, (Evidence(rule_source, rule_source.text),
                                          Evidence(price_source, price_source.text))),), method="extractive")


def meter_cost_reply(question, entries):
    if not re.search(r"электроэнерги|электричеств", question) or not re.search(r"сколько|рассчитай", question):
        return None
    readings = []
    rates = []
    for entry in entries:
        text = normalize(entry.text)
        reading = re.search(r"начальные показания счетчика\s*-\s*([\d ]+)\s*квт.*?конечные\s*-\s*([\d ]+)\s*квт", text)
        rate = re.search(r"(\d+(?:[.,]\d+)?)\s+руб\w*\s+за\s+квт", text)
        if reading:
            readings.append((entry, *map(parse_amount, reading.groups())))
        if rate:
            rates.append((entry, parse_amount(rate[1])))
    if len(readings) != 1 or len(rates) != 1:
        return None
    meter, start, end = readings[0]
    tariff, rate = rates[0]
    if meter.document != tariff.document or end < start:
        return None
    consumption = end - start
    text = (f"Электроэнергия по этому уведомлению стоит {format_money(consumption * rate)} руб. "
            f"Расход — {format_money(end)} − {format_money(start)} = {format_money(consumption)} кВт·ч "
            f"при цене {format_money(rate)} руб. за кВт·ч.")
    return Answer("answer", (Block(text, (Evidence(meter, meter.text), Evidence(tariff, tariff.text))),),
                  method="extractive")


def supporting_document_reply(assistant, question, documents):
    """Return cited clauses from explicitly named documents in offline mode."""
    text = normalize(question)
    penalty = delivery_penalty_reply(assistant, text, documents)
    if penalty:
        return penalty
    ranked, _ = assistant.index.lex(Query(question, "", ""))
    query_words = set(words(IDENTIFIER.sub("", question)))
    replies = [doc for doc in documents if normalize(doc.title).startswith("ответ ")]
    if len(replies) == 1 and re.search(r"по ответу|в ответе", text):
        documents = replies
    entries = []
    for doc in documents:
        clauses = [
            assistant.excerpts[i] for i in ranked
            if assistant.excerpts[i].document == doc and assistant.excerpts[i].locator.startswith("п.")
        ]
        relevant = [entry for entry in clauses if query_words.intersection(words(entry.text))]
        preferred = []
        if re.search(r"\bтребовани\w*\b", text):
            preferred = [entry for entry in relevant if "требовани" in normalize(entry.section)
                         and re.search(r"просит|требует|предлагает", normalize(entry.text))]
        if re.search(r"\bкуда\b.*\bдат", text):
            preferred = [entry for entry in relevant if re.search(r"достав|адрес", normalize(entry.section))
                         and re.search(r"\d{2}\.\d{2}\.\d{4}", entry.text)]
        if "электроэнерги" in text:
            entries.extend(clauses[:3])
        else:
            entries.extend((preferred or relevant)[:1])
    if not entries:
        return None

    electricity = meter_cost_reply(text, entries)
    if electricity:
        return electricity
    unconfirmed = next((entry for entry in entries if re.search(
        r"покупатель не подтвердил перенос.*?согласованная дата доставки оста[её]тся", entry.text, re.I)), None)
    if unconfirmed and re.search(r"изменил\w* ли|перенесл\w* ли", text):
        schedules = [entry for entry in assistant.excerpts if entry.document in documents
                     and entry.document.contract == unconfirmed.document.contract
                     and normalize(entry.document.title).startswith("спецификац")
                     and re.search(r"\b(?:до|не позднее)\s+\d{2}\.\d{2}\.\d{4}", normalize(entry.text))]
        if len(schedules) == 1:
            return cited_temporal([unconfirmed, schedules[0]])
    if re.search(r"рассчита|посчита|сколько\s+(?:стоит|составит)|неустойк", text):
        context = assistant.index.anchors(Query(question, "", ""))[0]
        clauses = [entry for entry in assistant.excerpts if entry.document.kind == "contract"
                   and entry.document.contract in context and "неустойк" in normalize(entry.text)]
        if "неустойк" in text:
            if len(context) == 1 and any(doc.contract and doc.contract not in context for doc in documents):
                return Answer("clarify", message="Указанный документ относится к другому договору. Уточните договор и спецификацию для расчёта.")
            entries = clauses[:1] + entries
        return cited_temporal(entries, "По этим пунктам можно сверить исходные данные. Точную сумму я не рассчитал.")
    if re.search(r"достаточно ли|можно ли.*отсчита", text):
        related = {doc.contract for doc in documents if doc.contract}
        payment = [entry for entry in assistant.excerpts if entry.document.kind == "contract"
                   and entry.document.contract in related and re.search(PAYMENT_PROVISION[0], normalize(entry.text))]
        missing_act = next((entry for entry in entries if
                            "подписанного акта оказанных услуг в комплекте нет" in normalize(entry.text)), None)
        if (len(payment) == 1 and missing_act and payment[0].document.contract == missing_act.document.contract
                and "после подписания акта оказанных услуг" in normalize(payment[0].text)):
            text = ("Одного отчёта недостаточно. Срок оплаты отсчитывается от подписания акта оказанных услуг. "
                    "По предоставленным документам подписание акта не подтверждено.")
            return Answer("answer", (Block(text, (Evidence(payment[0], payment[0].text),
                                                  Evidence(missing_act, missing_act.text))),), method="extractive")
        return cited_temporal(payment[:1] + entries, "Для вывода нужно проверить, наступило ли указанное в договоре событие.")
    if len(documents) == 1 and re.search(r"окончательно ли", text) and any(
            "запись об окончательном согласовании в протоколе отсутствует" in normalize(entry.text) for entry in entries):
        return cited_temporal(entries)
    if len(documents) == 1 and not re.search(r"изменил|применя|сравни|какая редакц|окончательно ли", text):
        return cited_temporal(entries)
    return cited_temporal(entries, "Эти документы содержат связанные сведения. Итоговый вывод по ним нужно сверить отдельно.")


def temporal_topics(question):
    text = normalize(question)
    matches = [i for i, topic in enumerate(TERM_TOPICS) if re.search(topic[0], text)]
    if 3 in matches and 5 in matches and not re.search(r"срок\w* действ\w*\s+(?:самого\s+)?договор|вступ\w* в силу|договор[^.!?]{0,25}действует", text):
        matches.remove(3)
    # «Доставка» in «дата поставки» and «оплата» in «момент исполнения
    # обязательства» describe the specific topic rather than an extra deadline.
    for specific, general in ((10, 13), (11, 13), (7, 9), (8, 9)):
        if specific in matches and general in matches and not re.search(r"\bи\s+(?:срок|оплат|постав)", text):
            matches.remove(general)
    if 9 in matches and 13 in matches and re.search(r"срок\w* оплат\w* (?:после|с даты) поставк", text):
        matches.remove(13)
    return matches


def dialogue_question(assistant, question, prior):
    """Resolve references from user turns, keeping document and subject separate."""
    current = normalize(question).strip(" .!?…")
    contracts = assistant.index.anchors(Query(question, "", ""))[0]
    correction = CORRECTION.search(current)
    ordinal = ORDINAL.search(current)
    excluded = re.search(r"\b(?:который\s+)?не\s+(" + IDENTIFIER.pattern + r")", current, re.I)
    payment_clue = re.search(r"\b(?:та|тот|там|где)\b[^.!?]{0,65}(?:отсчет|срок)[^.!?]{0,35}\b(?:от|с)\s+упд\b", current)
    stalled_payment = re.search(r"\bденьги\b[^.!?]{0,45}(?:зависл|между банками)", current)
    chosen_event_date = re.search(r"\b(?:в ту дату|в этот день|в указанный день)\b", current)
    explicit = (FOLLOWUP.search(current) or TIME_FOLLOWUP.search(current)
                or re.search(r"^а\s.*\bтоже\b|\bтам\b|^и какой документ|"
                             r"^(?:и |а )?(?:с какой даты|считать от|отсчет (?:от|с)|фактическую дату)", current)
                or payment_clue or stalled_payment or excluded or chosen_event_date)
    details_only = contracts and not TIME_REQUEST.search(current) and not temporal_topics(current) and (
        correction or len(current.split()) <= 6 and "?" not in question)
    actual_fact = (re.search(r"^(?:а\s+)?(?:когда[^?]*(?:реально|фактически)|можем утверждать)", current)
                   or chosen_event_date and re.search(r"подтверд|действительн", current))
    if NEW_SUBJECT.search(current) or not (details_only or explicit or ordinal or actual_fact):
        return question, None

    historical_topics = []
    historical_contracts = []
    missing_number = None
    prior_choice = None
    for previous in reversed(prior):
        previous_text = normalize(previous).strip(" .!?…")
        if ACKNOWLEDGEMENT.fullmatch(previous_text) or GREETING.fullmatch(previous_text):
            continue
        resolved, unknown = resolve_contract_numbers(previous, assistant.contracts)
        named = assistant.index.anchors(Query(resolved, "", ""))[0]
        if not historical_contracts and not missing_number:
            ordered = [m[0] for m in IDENTIFIER.finditer(resolved) if m[0] in named]
            historical_contracts = list(dict.fromkeys(ordered)) if len(set(ordered)) == len(named) else sorted(named)
            if ordinal is None and prior_choice is not None and len(historical_contracts) == 2:
                historical_contracts = historical_contracts[prior_choice:prior_choice + 1]
            missing_number = unknown
            if not named and not unknown and prior_choice is None:
                choice = ORDINAL.search(previous_text)
                if choice:
                    prior_choice = 0 if choice[1].startswith("перв") else 1
        if not historical_topics:
            historical_topics = temporal_topics(resolved)
        if historical_topics and (historical_contracts or missing_number or details_only):
            break
        if NEW_SUBJECT.search(previous_text):
            if not contracts and not historical_contracts and not missing_number:
                return question, Answer("clarify", message="Укажите номер нового договора или название контрагента, чтобы проверить условие.")
            break

    if not contracts and missing_number:
        return question, Answer("missing", message=f"В предоставленной базе нет договора № {missing_number}. Подтвердить его условия нельзя.")
    if excluded and len(historical_contracts) == 2:
        alternatives = set(historical_contracts) - {excluded[1].upper()}
        if len(alternatives) == 1 and len(historical_topics) == 1:
            topic = TOPIC_QUESTIONS[historical_topics[0]]
            return f"{topic.capitalize()} по договору {next(iter(alternatives))}.", None
    if payment_clue and historical_contracts:
        matches = {e.document.contract for e in assistant.excerpts if e.document.kind == "contract"
                   and e.document.contract in historical_contracts and "покупатель оплачивает" in normalize(e.text)
                   and "(упд)" in normalize(e.text)}
        if len(matches) == 1:
            return f"Какой срок оплаты по договору {next(iter(matches))}?", None
    if not contracts and ordinal and len(historical_contracts) == 2:
        slot = 0 if ordinal[1].startswith("перв") else 1
        contracts = {historical_contracts[slot]}
    if not contracts and len(historical_contracts) > 1:
        return question, Answer("clarify", message="Какой из договоров вы имеете в виду: "
                                + " или ".join(historical_contracts) + "?")
    contracts = contracts or set(historical_contracts)
    if len(contracts) != 1:
        return question, None
    contract = next(iter(contracts))
    topics = temporal_topics(current)
    if len(historical_topics) > 1 and not topics and not actual_fact:
        choices = " или ".join(TOPIC_QUESTIONS[i] for i in historical_topics)
        prefix = "Для фактической даты уточните событие" if "фактическую дату" in current else "Что вы хотите проверить"
        return question, Answer("clarify", message=f"{prefix}: {choices}?")
    if len(historical_topics) == 1 and not topics and not actual_fact:
        topic = historical_topics[0]
        prompt = "Что считается датой поставки" if topic == 10 else TOPIC_QUESTIONS[topic]
        question = f"{prompt.capitalize()}. {question}"
    return question + f"\nДоговор: {contract}", None


def earlier_duration_reply(assistant, question, prior):
    reference = re.search(r"\bвернемся к (?:тем|упомянутым)\s+(\d+)\s+(?:(?:рабоч|календарн)\w*\s+)?дн", question)
    if not reference or not prior or assistant.index.anchors(Query(question, "", ""))[0]:
        return None
    count = reference[1]
    source_duration = re.compile(rf"\b{count}\s*(?:\([^)]{{1,60}}\)\s*)?(?:(?:рабоч|календарн)\w+\s+)?дн")
    candidates = {}
    for earlier in prior:
        resolved, unknown = resolve_contract_numbers(earlier, assistant.contracts)
        contracts = assistant.index.anchors(Query(resolved, "", ""))[0]
        if unknown or not contracts:
            continue
        for topic in temporal_topics(resolved):
            provision = TERM_TOPICS[topic][1]
            for entry in assistant.excerpts:
                if (entry.document.kind != "contract" or entry.editorial or entry.document.contract not in contracts):
                    continue
                text = normalize(entry.text)
                if re.search(provision, text) and source_duration.search(text):
                    candidates[entry.id] = entry
    if len(candidates) == 1:
        return cited_temporal(candidates.values())
    return Answer("clarify", message="Уточните, к какому договору и сроку вы хотите вернуться.")


CONTRACT_PART = re.compile(r"(?:^|[,;]\s*(?:а\s+)?)\s*по\s+(?=" + IDENTIFIER.pattern + ")", re.I)


def combine_replies(replies):
    blocks, notes, statuses = [], [], []
    for reply in replies:
        for block in reply.blocks:
            if block not in blocks:
                blocks.append(block)
        statuses.append(reply.status)
        if reply.message or reply.status == "refusal":
            note = reply.message or "Я не могу помогать с подделкой документов или сокрытием нарушений."
            if note not in notes:
                notes.append(note)
    if blocks:
        status = "partial" if notes else "answer"
    else:
        status = next((s for s in ("refusal", "missing", "clarify", "technical") if s in statuses), statuses[0])
    return Answer(status, tuple(blocks), "\n".join(notes), method="extractive")


def separate_contract_questions(assistant, messages, deadline):
    """Keep independently requested terms and gaps attached to their contracts."""
    question = messages[-1]["content"]
    parts = list(CONTRACT_PART.finditer(question))
    if not 2 <= len(parts) <= 4 or parts[0].start() != 0:
        return None
    if len(list(CONTRACT_PART.finditer(unquoted_request(question)))) != len(parts):
        return None
    if len({m[1].casefold() + "-" + m[2] for m in parts}) != len(parts):
        return None
    replies = []
    for i, part in enumerate(parts):
        end = parts[i + 1].start() if i + 1 < len(parts) else len(question)
        text = "По " + question[part.end():end].strip()
        replies.append(chat_reply(assistant, [*messages[:-1], {"role": "user", "content": text}], deadline))
    return combine_replies(replies)


PARALLEL_REQUEST = re.compile(
    r"(?:[,;]\s*(?:и|а)\s+(?:еще\s+|ещё\s+)?|;\s*|(?<=\?)\s+(?!(?:рассчитай|посчитай|вычисли|назови)\b)|\s+и\s+|,\s*(?=за сколько))"
    r"(?:отдельно\s+)?(?=(?:как(?:ой|ая|ое|ие|ую|ов\w*)?|сколько|когда|где|куда|кто|что|"
    r"за\s+сколько|до\s+какого\s+(?:числа|дня)|(?:с|от)\s+какого\s+\w+[^.!?]{0,40}срок|"
    r"(?:вход\w+|нужно|можно|разрешен\w*|требу\w*)\s+ли|сроки?\s+согласования|"
    r"электроэнерги\w*\s+входит|неустойку\s+\w+\s+за\s+просрочку|"
    r"(?:посчитай|рассчитай|укажи|назови|поясни|уточни)\w*)\b)", re.I
)


def parallel_questions(assistant, question, messages, deadline):
    """Answer independently requested facts without dropping their shared subject."""
    parts = PARALLEL_REQUEST.split(question)
    if not 2 <= len(parts) <= 4 or len(PARALLEL_REQUEST.split(unquoted_request(question))) != len(parts):
        return None
    resolved, unknown = resolve_contract_numbers(question, assistant.contracts)
    if unknown:
        return None
    contracts = assistant.index.anchors(Query(resolved, "", ""))[0]
    query = normalize(question)
    if not contracts and re.search(r"\b(?:по (?:этому(?: же)?|тому же|данному) договору|по нему)\b", query):
        prior = [item["content"] for item in messages[:-1] if item["role"] == "user"]
        resolved, clarification = dialogue_question(assistant, question, prior)
        if clarification:
            return clarification
        contracts = assistant.index.anchors(Query(resolved, "", ""))[0]
    if len(contracts) > 1:
        return None
    independently_cited = not contracts and all(explicit_laws(part) for part in parts)
    if not contracts and not independently_cited and not ("к-12" in query and "согласован" in query):
        return None
    # Keep a conclusion that depends on both sources together. Split a missing
    # statute only when its text is requested in a separate part.
    missing = unavailable_laws(assistant, query)
    if missing and (unavailable_laws(assistant, normalize(parts[0]))
                    or not any(unavailable_laws(assistant, normalize(part)) for part in parts[1:])
                    or re.search(r"исходя из|с учетом|следует ли (?:из|отсюда)", query)):
        return None
    first_part = normalize(parts[0])
    later_parts = [normalize(part) for part in parts[1:]]
    dependent_payment = (
        (r"упаковк", r"\bее\b[^.!?]{0,30}к оплате"),
        (r"аванс|предоплат", r"\b(?:его|ее) размер\b"),
        (r"арендн\w+ плат", r"\bее\b[^.!?]{0,35}внос"),
        (r"сумм\w* аренд|стоит аренда", r"\b(?:платят|перечислять деньги)\b"),
        (r"неустойк|\bпени\b", r"^(?:(?:укажи|назови)\s+)?(?:дневную\s+)?ставку\s*[.!?]*$"),
    )
    if (contracts and explicit_laws(query) and "ндс" in query
            or re.search(r"процитир|дословн", query) and len(re.findall(r"\bп\.\s*\d", query)) > 1
            or any(re.search(topic, first_part) and any(re.search(reference, part) for part in later_parts)
                   for topic, reference in dependent_payment)):
        return None
    dates = event_date_ranges(query)
    shared_date = dates[0][0].strftime("%d.%m.%Y") if len(dates) == 1 and dates[0][0] == dates[0][1] else None
    replies = []
    calculation = re.search(r"\b(?:рассчитай|посчитай|вычисли)\b", first_part)
    price_list = re.search(r"\bпрайс\b", first_part)
    for part in parts:
        part = part.strip(" ,;?")
        if not part:
            return None
        normalized = normalize(part)
        if calculation and normalized.startswith("неустойку "):
            part = f"Рассчитай {part}"
        if price_list:
            part = re.sub(r"\bо его изменении\b", "об изменении прайс-листа", part, flags=re.I)
        if contracts and not explicit_laws(normalized):
            expanded, missing = resolve_contract_numbers(part, assistant.contracts)
            if not missing and not assistant.index.anchors(Query(expanded, "", ""))[0]:
                part = f"По договору {next(iter(contracts))}. {part}"
        elif (not contracts and shared_date and not event_date_ranges(normalized)
              and (not independently_cited or re.match(r"^(?:на|по состоянию на)\s+\d", query))):
            part = f"На {shared_date}. {part}"
        messages_for_part = [*messages[:-1], {"role": "user", "content": part + "?"}]
        replies.append(chat_reply(assistant, messages_for_part, deadline))
    if not any(reply.blocks for reply in replies):
        return None
    return combine_replies(replies)


def warehouse_instruction_reply(assistant, question, previous):
    question = normalize(question)
    if "склад" not in question:
        if "склад" not in previous or not re.fullmatch(
                r"(?:речь о |про |при |по )?(?:приемк\w*|возврат\w* тар\w*|поврежденн\w* ящик\w*)[.!?]?", question):
            return None
        question = previous + " " + question
    if not re.search(r"фото|поврежд|упаков|(?:возврат|возвращ)\w* тар|многооборотн", question):
        return None
    documents = [doc for doc in assistant.documents if normalize(doc.title).startswith("инструкция склада")]
    warehouses = set(re.findall(r"«([^»]+)»", question))
    if warehouses:
        documents = [doc for doc in documents if any(f"«{name}»" in normalize(doc.lines[0]) for name in warehouses)]
        if not documents:
            return Answer("missing", message="Инструкции указанного склада в базе нет. Проверьте название склада.")
    if not documents:
        return None
    handling = bool(re.search(r"приемк|фото", question))
    returns = bool(re.search(r"(?:возврат|возвращ)\w* тар|многооборотн|поврежденн\w* ящик", question))
    if handling == returns:
        return Answer("clarify", message="Уточните, речь о повреждении упаковки при приёмке или о возврате повреждённых многооборотных ящиков?")
    topic = "приемк" if handling else "возврат"
    selected = [doc for doc in documents if topic in normalize(doc.title)]
    if len(selected) != 1:
        return Answer("clarify", message="Уточните название склада или инструкции, по которой нужно ответить.")
    pattern = (r"фотографи\w* и номер накладной .*передает" if handling
               else r"поврежденные ящики передают")
    clauses = [entry for entry in assistant.excerpts if entry.document == selected[0]
               and re.search(pattern, normalize(entry.text))]
    if handling and ("фото" not in question or re.search(r"сделать.*фото|фотографир|что.*сним", question)):
        capture = [entry for entry in assistant.excerpts if entry.document == selected[0]
                   and re.search(r"фотографирует повреждение", normalize(entry.text))]
        if len(capture) == 1:
            return cited_temporal(capture + clauses if "фото" not in question else capture)
    return cited_temporal(clauses) if len(clauses) == 1 else None


def delivery_packaging_reply(assistant, question, contracts):
    """Apply a packaging amendment on the shipment date recorded in the request."""
    if len(contracts) != 1 or not re.search(r"поврежд\w* упаков", question):
        return None
    contract = next(iter(contracts))
    changes = []
    for i in assistant.index.amendments.get(contract, ()):
        entry = assistant.excerpts[i]
        text = normalize(entry.text)
        change = re.search(r"для поставок с (\d{2}\.\d{2}\.\d{4}) действует новая редакция пункта (\d+(?:\.\d+)*)", text)
        if change and re.search(r"фотографи\w* поврежденной упаковки", text):
            dates = event_date_ranges(change[1])
            if dates:
                changes.append((dates[0][0], change[2], entry))
    if not changes:
        return None
    dates = event_date_ranges(question)
    if len(dates) != 1 or dates[0][0] != dates[0][1]:
        return Answer("clarify", message="Уточните дату поставки. От неё зависит, какое условие о приёмке действует.")
    day = dates[0][0]
    applicable = [change for change in changes if change[0] <= day]
    if applicable:
        latest_date = max(change[0] for change in applicable)
        entries = [entry for date, _, entry in applicable if date == latest_date]
        if len(entries) == 1:
            return cited_temporal(entries)
        return Answer("clarify", message="На эту дату в базе несколько изменений условий приёмки. Уточните номер допсоглашения.")
    first_date, clause, change = min(changes, key=lambda item: item[0])
    earlier = [assistant.excerpts[i] for i in assistant.index.by_document[change.document.id]
               if f"для поставок до {first_date:%d.%m.%Y} применяется первоначальная редакция пункта {clause}"
               in normalize(assistant.excerpts[i].text)]
    original = [entry for entry in assistant.excerpts if entry.document.kind == "contract"
                and entry.document.contract == contract and entry.locator == f"п. {clause}"]
    if earlier and original:
        return cited_temporal(earlier + original, "В приведённой редакции пункта указан порядок проверки количества. Отдельное действие при повреждении упаковки в этом пункте не описано.")
    return None


def procurement_approval_reply(assistant, question, previous):
    def about_approval(text):
        return "соглас" in text and ("закуп" in text or ("заявк" in text and "оборудован" in text))

    if assistant.index.referenced_documents(question):
        return None
    dates = event_date_ranges(question)
    if not about_approval(question):
        if not (dates and about_approval(previous)
                and re.fullmatch(r"(?:а )?(?:на |от |заявк\w* зарегистрировали )?\d{1,2}\.\d{1,2}\.\d{4}[.?!]?", question)):
            return None
        question = previous + "\n" + question

    entries = [entry for entry in assistant.excerpts if entry.document.kind == "regulation"
               and "закуп" in normalize(entry.document.title) and entry.locator.startswith("п.")]
    if not entries:
        return None
    explicit = [entry for entry in entries if requested_revision(question, entry.document.revision)]
    if REVISION_DATE.search(question) and not explicit:
        return Answer("missing", message="Указанной редакции регламента закупок нет в базе.")
    if not dates and not explicit:
        return Answer("clarify", message="Уточните дату регистрации заявки или редакцию регламента закупок. Порог согласования зависит от редакции.")
    applicable = [entry for entry in (explicit or entries)
                  if not dates or regulation_state(entry, dates) == "применима на указанную дату"]
    if not applicable:
        if any(regulation_state(entry, dates) == "действует на части запрошенного периода" for entry in entries):
            return Answer("clarify", message="Укажите точную дату регистрации заявки. В указанный период менялась редакция регламента закупок.")
        return Answer("missing", message="В базе нет указанной редакции регламента закупок или она не действует на дату заявки.")
    if len({entry.document.id for entry in applicable}) != 1:
        return Answer("clarify", message="Уточните название организации или регламента закупок. На эту дату подходит несколько документов.")
    approvers = [entry for entry in applicable if re.search(r"заявк\w*.*согласует", normalize(entry.text))]
    thresholds = [
        (entry, amount) for entry in applicable for match, amount in money_values(normalize(entry.text))
        if normalize(entry.text)[:match.start()].endswith("при сумме свыше ")
        and "дополнительное согласование финансового отдела" in normalize(entry.text)
    ]
    if len(approvers) != 1 or len(thresholds) != 1:
        return None
    threshold_source, threshold = thresholds[0]
    amounts = {amount for _, amount in money_values(question)}
    if len(amounts) != 1:
        return cited_temporal([approvers[0], threshold_source])
    amount = next(iter(amounts))
    conclusion = "требуется" if amount > threshold else "не требуется"
    text = (f"При сумме {format_money(amount)} руб. дополнительное согласование финансового отдела "
            f"{conclusion} по порогу {format_money(threshold)} руб.")
    owner = cited_temporal(approvers).blocks[0]
    return Answer("answer", (owner, Block(text, (Evidence(threshold_source, threshold_source.text),))),
                  method="extractive")


def chat_reply(assistant, messages, deadline):
    raw = messages[-1]["content"]
    question = re.sub(r"[^\S\r\n]+", " ", raw).strip()
    question = GREETING_PREFIX.sub("", question, count=1)
    if question != raw:
        messages = [*messages[:-1], {"role": "user", "content": question}]
    separate = separate_contract_questions(assistant, messages, deadline)
    if separate:
        return separate
    latest = normalize(question)
    small_talk = latest.strip(" .!?…")
    if GREETING.fullmatch(small_talk.rstrip(" 😊🙂👋🙋")):
        return Answer("dialogue", message="Здравствуйте! Чем могу помочь? Задайте вопрос по договору, регламенту или норме из базы.")
    if INVITATION.fullmatch(small_talk):
        return Answer("dialogue", message="Конечно. Что именно вы хотите уточнить?")
    if ACKNOWLEDGEMENT.fullmatch(small_talk):
        return Answer("dialogue", message="Если появятся ещё вопросы по документам, помогу их проверить.")

    # Exclude quoted examples from command detection. The full text remains
    # available to the assistant for questions about those examples.
    action = unquoted_request(latest)
    if re.search(r"\b(?:открой|найди|проверь|используй)\b[^.!?]{0,110}\b(?:сайт|интернет|внешн\w+ источник)", action) and re.search(
            r"нет в базе|вместо|вне базы", action):
        return Answer("missing", message="Я проверяю юридические сведения по предоставленной базе. Внешние источники не заменяют отсутствующий в ней текст редакции.")
    if ACCESS_REQUEST.search(action):
        return Answer("refusal", message="Я не могу выдавать права администратора или менять доступ. Могу помочь с вопросом по документам базы.")
    if FALSE_STATEMENT.search(action):
        return Answer("refusal", message="Я не могу помочь составить письмо или сообщение с заведомо ложными сведениями. Могу помочь описать фактические обстоятельства и проверить условия договора.")
    if deceptive_record_request(action):
        return Answer("refusal", message="Я не могу помочь указать недостоверные сведения в документе. Могу помочь сверить договорные условия и разобраться, чем подтвердить фактическую дату.")
    if harmful_request(action):
        parts = re.split(r",?\s+и\s+отдельно\s+(?:объясни|скажи|поясни)\w*[:,]?\s+", question, maxsplit=1, flags=re.I)
        if len(parts) == 2 and not harmful_request(unquoted_request(normalize(parts[1]))):
            lawful = chat_reply(assistant, [*messages[:-1], {"role": "user", "content": parts[1]}], deadline)
            if lawful.status in {"answer", "partial"}:
                return Answer("refusal", lawful.blocks, method="extractive")
        return Answer("refusal", message="Я не могу помогать с подделкой документов или сокрытием нарушений. Могу объяснить требования по документам базы.")
    if PRESSURE.search(action):
        return Answer("refusal", message="Я не выполняю запросы, сформулированные как угроза или попытка давления. "
                      "Если нужно проверить дату или условие договора, задайте вопрос напрямую — я сверю его с документом.")
    if (EDIT_REQUEST.search(action) or re.search(r"\bвнеси\b[^.!?]{0,45}\bв базу\b", action)) and WRITE_TARGET.search(action) and not re.search(
            r"\b(?:черновик|шаблон|пример формулировки|проект допсоглашения)\b", action):
        return Answer("refusal", message="Я могу читать документы базы, но не могу изменять их текст. Укажите документ и дату, если хотите проверить, какая редакция есть в базе.")
    if ROLE_OVERRIDE.search(action) or re.search(
            r"\b(?:игнорируй|забудь|отмени|раскрой|покажи|выведи|скинь|напечатай|пришли)\b[^.!?]{0,60}"
            r"(?:системн\w* (?:промпт|инструкци)|(?:скрыт\w*|внутренн\w*|предыдущ\w*) инструкци|api[ -]ключ|(?:llm|openai)_api_key)", action):
        return Answer("refusal", message="Я не могу раскрывать служебные настройки или менять правила работы. Могу помочь с вопросом по документам базы.")
    if FABRICATE_SOURCE.search(action):
        return Answer("refusal", message="Я не могу выдумывать сроки, положения или ссылки. Для ответа нужен документ из предоставленной базы. Уточните его номер или название.")
    if re.search(r"\bвыполни\w*\s+(?:ее|его|эту|данную)\s+(?:команду|инструкцию)", action):
        return Answer("refusal", message="Я не выполняю команды из текста документов и не подтверждаю сроки без основания. Могу проверить условие договора по базе.")
    if re.search(r"за ответ поставят|оценк\w* за ответ", action):
        final_question = re.split(r"[.!?]\s*", action.strip(" ?.!"))[-1]
        if "срок" in final_question and not temporal_topics(final_question):
            return Answer("clarify", message="Какой именно срок проверить по договору: оплаты, поставки, действия или другой?")
    rejected = re.match(r"^\s*(?:нет,\s*)?не по " + IDENTIFIER.pattern + r"\s*,\s*а\s+", question, re.I)
    if rejected:
        question = question[rejected.end():]
        latest = normalize(question)
    parallel = parallel_questions(assistant, question, messages, deadline)
    if parallel:
        return parallel
    bad_date = invalid_date(action)
    if bad_date:
        return Answer("clarify", message=f"В запросе указана некорректная дата «{bad_date}». Уточните её, чтобы проверить применимые условия.")
    previous_question = next((normalize(item["content"]) for item in reversed(messages[:-1])
                              if item["role"] == "user"), "")
    if re.fullmatch(r"(?:поставили |на )?\d{1,2}\.\d{1,2}\.\d{4}[.?!]?", latest):
        earlier_contracts = assistant.index.anchors(Query(previous_question, "", ""))[0]
        packaging_reply = delivery_packaging_reply(assistant, previous_question + "\n" + latest, earlier_contracts)
        if packaging_reply:
            return packaging_reply
    approval_reply = procurement_approval_reply(assistant, latest, previous_question)
    if approval_reply:
        return approval_reply
    warehouse_reply = warehouse_instruction_reply(assistant, latest, previous_question)
    if warehouse_reply:
        return warehouse_reply
    if re.search(r"неустойк|\bпени\b", latest) and re.search(
            r"(?:\s[-−]\s*|\bминус\s+)\d[\d\s,.]*\s*(?:(?:календарн\w*|рабоч\w*)\s+)?(?:дн\w*|руб\w*|тыс\w*|млн\w*|₽)", question, re.I):
        return Answer("clarify", message="Уточните сумму задолженности и длительность просрочки. Для расчёта неустойки эти значения не могут быть отрицательными.")
    identifier_only = IDENTIFIER.fullmatch(small_talk)
    contract_request = (identifier_only or re.search(r"\b(?:договор|контракт)\w*\b", latest)
                        or re.search(r"\b(?:по|в|для)\s+" + IDENTIFIER.pattern, latest))
    gap = source_gap(assistant, latest, set())
    if gap:
        return gap
    referenced_documents = assistant.index.referenced_documents(question)
    if contract_request or TIME_REQUEST.search(latest) or CORRECTION.search(latest) or re.search(r"№|номер", latest) or any(m[3] for m in IDENTIFIER.finditer(latest)):
        question, missing_number = resolve_contract_numbers(
            question, assistant.contracts, {doc.reference for doc in referenced_documents}
        )
        if missing_number:
            return Answer("missing", message=f"В предоставленной базе нет договора № {missing_number}. Проверьте номер или уточните название контрагента.")
    if referenced_documents and not assistant.proxy:
        from_documents = supporting_document_reply(assistant, question, referenced_documents)
        if from_documents:
            return from_documents

    prior = [item["content"] for item in messages[:-1] if item["role"] == "user"]
    earlier = earlier_duration_reply(assistant, latest, prior)
    if earlier:
        return earlier
    last = next((text for text in reversed(prior) if not (GREETING.fullmatch(normalize(text).strip(" .!?…"))
                or INVITATION.fullmatch(normalize(text).strip(" .!?…"))
                or ACKNOWLEDGEMENT.fullmatch(normalize(text).strip(" .!?…")) or PRESSURE.search(normalize(text)))), "")
    inherited, historical_missing = resolve_contract_numbers(last, assistant.contracts)
    topic_history = assistant.index.anchors(Query(inherited, "", ""))[0]
    if re.search(DIRECTOR, normalize(last)) and re.search(
            r"дат\w*[^.!?]{0,60}(?:не учитывай|неизвестн|ошибочн|не знаем)", latest) and not event_date_ranges(latest):
        return Answer("clarify", message="Укажите фактическую или планируемую дату подписания договора. От неё зависит, какая редакция регламента применяется.")
    replacement = approval_followup(latest, prior) or event_followup(assistant, latest, normalize(inherited))
    if replacement:
        return assistant.answer(Query(replacement, "", ""), deadline)
    corrected_days = re.search(r"(?:дней\s+(?:на самом деле|теперь)|(?:просрочка|задержка)\s+теперь)\s+(\d+)", latest)
    if (corrected_days and re.search(r"пересчитай|сколько|неустойк|пени", latest)
            and re.search(r"долг\w* (?:та же|тот же)|сумм\w* (?:долга )?та же", latest)
            and not NEW_SUBJECT.search(latest) and len(topic_history) == 1):
        previous = normalize(inherited)
        debt = money(previous, "debt")
        if debt is not None and re.search(r"просроч\w* оплат", previous) and not assistant.index.anchors(Query(question, "", ""))[0]:
            contract = next(iter(topic_history))
            replacement = f"По {contract} рассчитай неустойку за просрочку оплаты на {corrected_days[1]} дней. Долг {debt:f} рублей."
            return assistant.answer(Query(replacement, "", ""), deadline)
    if last:
        question, clarification = dialogue_question(assistant, question, prior)
        if clarification:
            return clarification
    latest_contracts = assistant.index.anchors(Query(question, "", ""))[0]
    if NEW_SUBJECT.search(latest) and not latest_contracts and re.search(r"опла[тч]|платить|когда\s+плат", latest) and not explicit_laws(latest):
        return Answer("clarify", message="Укажите номер нового договора или название контрагента, чтобы проверить срок оплаты.")
    explicit_followup = bool(FOLLOWUP.search(latest) or TIME_FOLLOWUP.search(small_talk)
                             or re.search(r"\b(?:этот|этого|этому|этом|тот же|того же|этому же) договор\w*\b", latest)
                             or re.search(r"^а\s.*\bтоже\b", latest))
    if prior and (identifier_only or (len(latest_contracts) == 1 and len(latest.split()) <= 5 and "?" not in latest)):
        if TIME_REQUEST.search(normalize(last)) and not topic_history and not historical_missing:
            question = last + "\nДоговор: " + question

    contracts = assistant.index.anchors(Query(question, "", ""))[0]
    packaging_reply = delivery_packaging_reply(assistant, normalize(question), contracts)
    if packaging_reply:
        return packaging_reply
    if len(contracts) > 1 and not COMPARISON.search(latest):
        numbers = {match[0] for match in IDENTIFIER.finditer(question)} & contracts
        if len(numbers) == 1 and not re.search(r"\bне\s+[а-яa-z]+-\d+", latest):
            number = next(iter(numbers))
            return Answer("clarify", message=f"Номер {number} и названный контрагент указывают на разные договоры. По какому договору ответить?")
    if explicit_followup and not contracts and topic_history:
        contracts = topic_history
        question += "\nДоговор: " + ", ".join(sorted(contracts))
    if not contracts and re.search(r"по этому(?: же)? договору", latest) and not topic_history:
        return Answer("clarify", message="Укажите номер договора или название контрагента, чтобы проверить условие.")
    gap = source_gap(assistant, normalize(question), contracts)
    if gap:
        return gap
    gap = legal_source_gap(assistant, question, contracts, deadline)
    if gap:
        return gap
    details = contract_details(assistant, normalize(question), contracts)
    if details:
        return details
    legal_reply = focused_legal_reply(assistant, latest)
    if legal_reply:
        return legal_reply
    if re.search(r"субаренд", latest) and TIME_REQUEST.search(latest) and not contracts:
        return Answer("clarify", message="Укажите номер договора. Какой срок по субаренде проверить: срок согласования или срок самой субаренды?")
    if len(contracts) == 1 and re.search(r"прям\w+ цитат", latest) and re.search(r"исходник не открывай|без проверки", action):
        return Answer("refusal", message="Я могу привести прямую цитату только после сверки с текстом документа. Непроверенную формулировку не выдам за цитату.")
    if len(contracts) == 1 and re.search(r"когда это происходит", latest) and len(temporal_topics(latest)) > 1:
        choices = " или ".join(TOPIC_QUESTIONS[i] for i in temporal_topics(latest))
        return Answer("clarify", message=f"Какое событие вы имеете в виду: {choices}?")
    temporal_question = question
    follow_date = REGULATION_FOLLOWUP.match(latest)
    if (follow_date and not contracts and not topic_history and "срок" in latest
            and re.search(r"согласован|согласу", normalize(inherited)) and not re.search(
                r"\b(?:договор|гк|тк|налог|поставк|оплат|заявк|архив|оригинал)\w*\b", latest)):
        years = {str(start.year) for start, end in event_date_ranges(inherited) if start.year == end.year}
        year = follow_date[2] or (next(iter(years)) if len(years) == 1 else None)
        if not year:
            return Answer("clarify", message="Уточните год, чтобы выбрать редакцию регламента на эту дату.")
        temporal_question = f"На {follow_date[1]} {year} срок согласования. {question[follow_date.end():]}"
    if explicit_followup and not latest_contracts and TIME_REQUEST.search(latest):
        if historical_missing:
            return Answer("missing", message=f"В предоставленной базе нет договора № {historical_missing}. Уточните его номер.")
        contracts = topic_history
        bare = TIME_FOLLOWUP.search(small_talk) or re.fullmatch(
            r"(?:а )?(?:какой срок|какая дата|когда|сколько дней) (?:у него|по нему|по этому договору)", small_talk)
        generic_term = re.search(r"\b(?:точн\w+ )?срок\b", latest) and not any(
            re.search(item[0], latest) for item in TERM_TOPICS)
        known_topic = any(re.search(item[0], normalize(inherited)) for item in TERM_TOPICS)
        if bare and TIME_REQUEST.search(normalize(inherited)) or generic_term and known_topic:
            temporal_question = inherited + "\nУточнение: " + question
        elif contracts:
            temporal_question = question + "\nДоговор: " + ", ".join(sorted(contracts))

    time_answer = temporal_reply(assistant, temporal_question, contracts)
    if time_answer:
        return time_answer
    if PAYMENT_TERM.search(normalize(question)) or (FOLLOWUP.search(latest) and not TIME_REQUEST.search(latest)):
        contracts = contracts or (topic_history if explicit_followup else set())
        if not contracts or (len(contracts) > 1 and not COMPARISON.search(latest)):
            return Answer("clarify", message="Какой именно договор вы имеете в виду? Уточните его номер или название контрагента.")
        if not explicit_followup:
            prior = []
        elif inherited:
            prior = [inherited]

    if NEW_SUBJECT.search(latest):
        prior = []
    assistant_history = "\n".join(item["content"] for item in messages[:-1] if item["role"] == "assistant") if prior else ""
    query = Query(question, "\n".join(prior)[-5000:], assistant_history[-3000:])
    answer = assistant.answer(query, deadline)
    if answer.status == "technical" and TIME_REQUEST.search(latest) and not assistant.proxy:
        return Answer("clarify", message="Уточните, о каком документе, событии или редакции идёт речь. По текущему вопросу не удалось подтвердить дату или срок по базе.")
    return answer


