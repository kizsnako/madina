import zipfile
import zlib
import re
import io
import calendar
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from itertools import groupby

import pandas as pd
import plotly.express as px
import streamlit as st

st.set_page_config(page_title="VK и WhatsApp · Аналитика чатов", page_icon="💬", layout="wide")

st.markdown("""
<style>
.stApp {background:#fffaf6;color:#403832}
[data-testid="stMetric"] {background:#ffffff;border:1px solid #f1e5dc;padding:18px;border-radius:18px;box-shadow:0 3px 14px #6b49300b}
section[data-testid="stSidebar"] {background:#fff1e9}
h1,h2,h3 {color:#57443c}
div[data-testid="stFileUploader"] {background:#fff;border-radius:16px;padding:12px}
</style>
""", unsafe_allow_html=True)

st.title("💬 VK и WhatsApp · Аналитика чатов")
st.caption("Анализ переписки • обработка в памяти • нежная голубая и розовая палитра")
st.info("Загрузите ZIP из WhatsApp без распаковки или выберите TXT, HTML либо CSV. Сначала приложение покажет распознанные сообщения и попросит подтверждение. Полный текст вложений и содержимое квадратных скобок не учитываются в подсчёте слов.")

STOP = set("""а без более бы был была были было быть в вам вас весь во вот все всего всех вы где да даже для до его ее её если есть ещё же за здесь и из или им их к как ко когда кто ли либо мне много может мы на над надо наш не него нее неё нет ни них но ну о об один она они оно от по под при про раз с сам со так такой также там те тем то того той только том ты у уже чем что чтобы эта эти это я""".split())
ATTACH_TYPES = {
    "вложения без типа": [r"^вложение$"],
    "голосовые": [r"голосов", r"voice", r"audio_message"],
    "стикеры": [r"стикер", r"sticker"],
    "фото": [r"фото", r"photo", r"image", r"изображ"],
    "видео": [r"видео", r"video"],
    "документы": [r"документ", r"document", r"файл", r"file"]
}
DATE_PATTERNS = [
    (re.compile(r"(?P<d>\d{1,2}[./-]\d{1,2}[./-]\d{2,4})[ ,]+(?:в\s*)?(?P<t>\d{1,2}:\d{2}(?::\d{2})?)"), ["%d.%m.%Y %H:%M:%S","%d.%m.%Y %H:%M","%d/%m/%Y %H:%M","%d-%m-%Y %H:%M"]),
    (re.compile(r"(?P<d>\d{4}-\d{2}-\d{2})[ T,]+(?P<t>\d{1,2}:\d{2}(?::\d{2})?)"), ["%Y-%m-%d %H:%M:%S","%Y-%m-%d %H:%M"]),
]

def parse_dt(line):
    for pat, fmts in DATE_PATTERNS:
        m = pat.search(line)
        if m:
            raw = m.group("d") + " " + m.group("t")
            for fmt in fmts:
                try:
                    return datetime.strptime(raw, fmt)
                except ValueError:
                    pass
    return None

def clean_body(s):
    # Square-bracketed attachment labels/links are excluded from text statistics.
    return re.sub(r"\[[^\]]*\]", " ", s).strip()

def attachment_counts(raw):
    counts = Counter()
    for block in re.findall(r"\[([^\]]*)\]", raw, flags=re.S):
        low = block.lower()
        for typ, pats in ATTACH_TYPES.items():
            if any(re.search(p, low) for p in pats):
                counts[typ] += 1
    return counts

# Android: 23.12.2026, 14:02 - Автор: текст
# iOS: [12/23/26, 2:02:10 PM] Автор: текст
WA_HEADER = re.compile(
    r"^\s*\[?(\d{1,4})[./-](\d{1,2})[./-](\d{1,4})[ ,\u00a0\u202f]+"
    r"(\d{1,2}):(\d{2})(?::(\d{2}))?\s*([ap]\.?\s?m\.?)?"
    r"(?:\s*\]\s*|\s+[-–—]\s+)(.*)$", re.I
)
WA_LIMIT = 20 * 1024 * 1024


def read_zip_chat(data):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        files = [f for f in archive.infolist()
                 if f.filename.lower().endswith(".txt")
                 and "__MACOSX/" not in f.filename
                 and not f.filename.split("/")[-1].startswith(".")]
        if not files:
            raise ValueError("В ZIP нет TXT с сообщениями. Выберите экспорт чата WhatsApp.")
        files.sort(key=lambda f: (not f.filename.lower().endswith("_chat.txt"),
                                  "whatsapp" not in f.filename.lower(), -f.file_size))
        i = 0
        if len(files) > 1:
            i = st.selectbox("Выберите переписку внутри ZIP", range(len(files)),
                             format_func=lambda n: files[n].filename)
        info = files[i]
        if info.flag_bits & 1:
            raise ValueError("Выберите ZIP без пароля.")
        if info.file_size > WA_LIMIT:
            raise ValueError("Текст чата больше 20 МБ. Выберите меньший экспорт.")
        # Читаем только один TXT в память, без распаковки файлов на диск.
        with archive.open(info) as stream:
            text = stream.read(WA_LIMIT + 1)
        if len(text) > WA_LIMIT:
            raise ValueError("Текст чата больше 20 МБ.")
        return text


def parse_whatsapp(content):
    content = re.sub(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]", "", content)
    lines = content.splitlines()
    headers = [h for line in lines if (h := WA_HEADER.match(line))]
    if not headers:
        return []
    dates = [h for h in headers if len(h[1]) != 4]
    month_first = any(int(h[2]) > 12 for h in dates)
    if dates and not month_first and not any(int(h[1]) > 12 for h in dates):
        month_first = st.radio("Порядок даты в чате", ["День / месяц", "Месяц / день"],
                               index=int(bool(dates[0][7])), horizontal=True) == "Месяц / день"
    messages = []
    current = None
    for line in lines:
        h = WA_HEADER.match(line)
        if not h:
            if current is not None:
                current["raw"] += "\n" + line
            continue
        current = None
        author, sep, body = h[8].partition(":")
        if not sep or not author.strip():
            continue  # Системное уведомление без отправителя
        day, month, year, hour, minute = map(int, h.groups()[:5])
        if len(h[1]) == 4:
            year, day = day, year
        elif month_first:
            day, month = month, day
        if year < 100:
            year += 2000
        if h[7]:
            hour = hour % 12 + (12 if h[7].lower().startswith("p") else 0)
        dt = datetime(year, month, day, hour, minute, int(h[6] or 0))
        body = body.strip()
        if re.match(r"(?i)^(?:<media omitted>|<медиафайлы отсутствуют>|<без медиафайлов>|<файл не включен>|<прикреплено:|<attached:|.*\(file attached\)$)", body):
            body = "[вложение]"
        current = {"author": author.strip(), "date": dt, "raw": body}
        messages.append(current)
    return message_rows(messages)


def parse_chat(text):
    messages, current = [], None
    lines = text.replace("\r\n","\n").replace("\r","\n").split("\n")
    for line in lines:
        dt = parse_dt(line)
        if dt:
            prefix = line[:dt and (DATE_PATTERNS[0][0].search(line) or DATE_PATTERNS[1][0].search(line)).start()].strip()
            author = re.sub(r"^[\-\s•]+|[\s,:—-]+$", "", prefix)
            author = re.sub(r"^(сообщение от|от)\s*", "", author, flags=re.I).strip()
            if author:
                if current:
                    messages.append(current)
                current = {"author": author, "date": dt, "raw": ""}
                continue
        if current is not None:
            current["raw"] += ("\n" if current["raw"] else "") + line
    if current:
        messages.append(current)

    return message_rows(messages)


def parse_csv(content):
    table = pd.read_csv(io.StringIO(content), dtype=str, keep_default_na=False)
    if not {"author", "date", "text"}.issubset(table.columns):
        raise ValueError("Нужны столбцы author, date, text.")
    messages = []
    for i, (author, date, body) in enumerate(table[["author","date","text"]].itertuples(index=False, name=None), 2):
        dt = parse_dt(date)
        if not author.strip() or dt is None:
            raise ValueError(f"Строка {i}: проверьте автора и дату (ГГГГ-ММ-ДД ЧЧ:ММ:СС).")
        messages.append({"author": author.strip(), "date": dt, "raw": body})
    return message_rows(messages)


def message_rows(messages):
    rows = []
    for m in messages:
        raw = m["raw"].strip()
        body = clean_body(raw)
        ac = attachment_counts(raw)
        words = re.findall(r"[A-Za-zА-Яа-яЁёӘәҒғҚқҢңӨөҰұҮүҺһІі0-9]+(?:[-'][A-Za-zА-Яа-яЁёӘәҒғҚқҢңӨөҰұҮүҺһІі0-9]+)?", body.lower())
        emojis = re.findall(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]", body)
        rows.append({
            "author": m["author"], "date": m["date"], "text": body,
            "raw": raw, "words": words, "word_count": len(words),
            "char_count": len(body), "attachments": ac, "emojis": emojis
        })
    return rows

def fmt_seconds(v):
    if pd.isna(v): return "—"
    s = int(v)
    if s < 60: return f"{s} сек."
    if s < 3600: return f"{s//60} мин."
    if s < 86400: return f"{s//3600} ч. {(s%3600)//60} мин."
    return f"{s//86400} дн. {(s%86400)//3600} ч."

def longest_streak(days):
    days = sorted(set(days))
    best = cur = 0
    prev = None
    for d in days:
        cur = cur + 1 if prev and (d-prev).days == 1 else 1
        best = max(best, cur); prev = d
    return best

def get_stats(df, authors):
    out = {}
    for author in authors:
        x = df[df.author == author]
        lens = x.word_count
        at = Counter()
        for a in x.attachments: at.update(a)
        out[author] = {
            "messages": len(x), "words": int(lens.sum()),
            "avg_words": round(lens.mean(),1) if len(x) else 0,
            "max_words": int(lens.max()) if len(x) else 0,
            "attachments": at, "days": x.date.dt.date.nunique()
        }
    return out

uploaded = st.file_uploader("Загрузите файл переписки", type=["zip","txt","html","htm","csv"])
st.caption("Для WhatsApp лучше выбрать экспорт без медиа. Из ZIP читается только TXT до 20 МБ.")
demo = st.button("Открыть пример переписки", disabled=uploaded is not None)
if demo:
    st.session_state.demo_chat = True
if uploaded is not None:
    st.session_state.demo_chat = False
if uploaded or st.session_state.get("demo_chat", False):
    if uploaded:
        filename = uploaded.name.lower()
        raw_bytes = uploaded.getvalue()
    else:
        from pathlib import Path
        filename = "vk_chat_messages.csv"
        raw_bytes = Path(__file__).with_name(filename).read_bytes()
        st.caption("Учебный пример. Переписка и имена вымышлены.")
    whatsapp = filename.endswith(".zip")
    if whatsapp:
        try:
            raw_bytes = read_zip_chat(raw_bytes)
        except (zipfile.BadZipFile, RuntimeError, OSError, EOFError, zlib.error, OverflowError):
            st.error("Не удалось прочитать ZIP. Загрузите исходный архив WhatsApp без пароля.")
            st.stop()
        except ValueError as exc:
            st.error(str(exc))
            st.stop()
    try:
        content = raw_bytes.decode("utf-16" if raw_bytes.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")
    except UnicodeDecodeError:
        content = raw_bytes.decode("cp1251", errors="replace")
    if filename.endswith((".html",".htm")):
        content = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", content)
        content = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>", "\n", content)
        content = re.sub(r"<[^>]+>", " ", content)
        import html
        content = html.unescape(content)

    if whatsapp or (filename.endswith(".txt") and any(WA_HEADER.match(line.lstrip("\u200e\u200f")) for line in content.splitlines()[:30])):
        whatsapp = True
        try:
            rows = parse_whatsapp(content)
        except ValueError:
            st.error("Не удалось прочитать дату. Проверьте формат дат в экспорте WhatsApp.")
            st.stop()
        if not rows:
            st.error("В выбранном TXT не найдены сообщения WhatsApp. Проверьте файл внутри ZIP.")
            st.stop()
    elif filename.endswith(".csv"):
        try:
            rows = parse_csv(content)
        except ValueError as exc:
            st.error(f"Не удалось прочитать CSV. {exc}")
            st.stop()
    else:
        rows = parse_chat(content)
    if not rows:
        st.error("Не удалось распознать сообщения. Формат заголовков должен содержать имя автора и дату/время, например: «Вы, 23.12.2026 в 12:34».")
        st.stop()

    df = pd.DataFrame(rows).sort_values("date", kind="stable").reset_index(drop=True)
    authors = list(df.author.drop_duplicates())
    st.subheader("1. Проверка распознавания")
    c1,c2,c3 = st.columns(3)
    c1.metric("Распознано сообщений", f"{len(df):,}".replace(","," "))
    c2.metric("Период", f"{df.date.min():%d.%m.%Y} — {df.date.max():%d.%m.%Y}")
    c3.metric("Авторов", len(authors))
    st.write("**Авторы:** " + ", ".join(authors))
    found = Counter()
    for a in df.attachments: found.update(a)
    st.write("**Найденные вложения:** " + (", ".join(f"{k}: {v}" for k,v in found.items()) if found else "не обнаружены по распознаваемым меткам"))
    st.caption("Проверьте количество сообщений, период, авторов и типы вложений. До подтверждения подробная статистика не рассчитывается.")
    st.dataframe(df[["author","date","text"]].head(12), width="stretch")
    if not st.button("Подтверждаю распознавание — построить статистику", type="primary"):
        st.stop()

    st.divider()
    st.subheader("2. Общая статистика")
    stats = get_stats(df, authors)
    total_words = int(df.word_count.sum())
    cols = st.columns(4)
    cols[0].metric("Сообщения", f"{len(df):,}".replace(","," "))
    cols[1].metric("Слова", f"{total_words:,}".replace(","," "))
    cols[2].metric("Средняя длина", f"{df.word_count.mean():.1f} слов")
    cols[3].metric("Макс. длина", f"{df.word_count.max()} слов")

    palette = {a: ("#75BDEB" if i == 0 else "#E99AB5") for i,a in enumerate(authors)}
    st.subheader("3. Сравнение авторов")
    metric_rows=[]
    for a in authors:
        s=stats[a]
        metric_rows.append({"Автор":a,"Сообщения":s["messages"],"Слова":s["words"],"Средняя длина":s["avg_words"],"Макс. длина":s["max_words"]})
    st.dataframe(pd.DataFrame(metric_rows), width="stretch", hide_index=True)

    st.subheader("4. Активность")
    df["day"] = df.date.dt.date
    df["month"] = df.date.dt.to_period("M").astype(str)
    df["weekday"] = df.date.dt.day_name()
    df["hour"] = df.date.dt.hour
    daily = df.groupby(["day","author"]).size().reset_index(name="messages")
    monthly = df.groupby(["month","author"]).size().reset_index(name="messages")
    weekly = df.groupby(["weekday","author"]).size().reset_index(name="messages")
    hourly = df.groupby(["hour","author"]).size().reset_index(name="messages")
    l,r=st.columns(2)
    with l:
        st.plotly_chart(px.line(monthly,x="month",y="messages",color="author",markers=True,color_discrete_map=palette,title="Сообщения по месяцам"),width="stretch")
    with r:
        st.plotly_chart(px.bar(weekly,x="weekday",y="messages",color="author",barmode="group",color_discrete_map=palette,title="По дням недели"),width="stretch")
    st.plotly_chart(px.bar(hourly,x="hour",y="messages",color="author",barmode="group",color_discrete_map=palette,title="Активность по часам"),width="stretch")

    st.subheader("5. Диалог и ответы")
    df["gap_hours"] = df.date.diff().dt.total_seconds()/3600
    starts = Counter()
    for i,row in df.iterrows():
        if i == 0 or row.date - df.loc[i-1,"date"] > timedelta(hours=6):
            starts[row.author] += 1
    last_author = df.iloc[-1].author
    reply = []
    for i in range(1,len(df)):
        if df.iloc[i].author != df.iloc[i-1].author:
            sec=(df.iloc[i].date-df.iloc[i-1].date).total_seconds()
            if sec >= 0: reply.append(sec)
    runs=[]
    for a,g in groupby(df.author):
        runs.append((a,len(list(g))))
    night=df[df.hour.between(0,5)]
    a,b,c=st.columns(3)
    a.metric("Чаще начинает разговор", starts.most_common(1)[0][0] if starts else "—")
    b.metric("Последнее сообщение", last_author)
    b.metric("Медианное время ответа", fmt_seconds(pd.Series(reply).median()) if reply else "—")
    c.metric("Ночные сообщения (00–06)", len(night))
    st.write("**Инициатива после паузы более 6 часов:** " + " · ".join(f"{a}: {n}" for a,n in starts.items()))
    st.write("**Самая длинная серия сообщений подряд:** " + (f"{max(runs,key=lambda z:z[1])[0]} — {max(runs,key=lambda z:z[1])[1]}" if runs else "—"))
    st.write("**Самая длинная серия дней с перепиской:**", longest_streak(df.day))
    gaps=df.date.diff().dt.total_seconds()
    st.write("**Самая длинная пауза между сообщениями:**", fmt_seconds(gaps.max()) if len(gaps.dropna()) else "—")

    st.subheader("6. Топ слов, фразы и эмодзи")
    words=Counter()
    for ws in df.words:
        words.update(w for w in ws if len(w)>2 and w not in STOP and not w.isdigit())
    top=words.most_common(30)
    if top:
        wdf=pd.DataFrame(top,columns=["Слово","Частота"])
        st.plotly_chart(px.bar(wdf,x="Частота",y="Слово",orientation="h",title="Топ-30 слов"),width="stretch")
        st.markdown(" ".join(f'<span style="font-size:{14+min(n,30)}px;background:#fff0e7;padding:5px 9px;border-radius:12px;margin:3px;display:inline-block">{w}</span>' for w,n in top),unsafe_allow_html=True)
    phrase=Counter()
    for ws in df.words:
        filtered=[w for w in ws if w not in STOP and len(w)>2]
        for n in (2,3):
            phrase.update(tuple(filtered[i:i+n]) for i in range(max(0,len(filtered)-n+1)))
    st.write("**Частые фразы:**", ", ".join(" ".join(k)+f" ({v})" for k,v in phrase.most_common(15)) or "недостаточно данных")
    emo=Counter(e for es in df.emojis for e in es)
    st.write("**Эмодзи:**", " ".join(f"{e} ×{n}" for e,n in emo.most_common(30)) or "не найдены")

    st.subheader("7. Стиль общения")
    style=[]
    for author in authors:
        x=df[df.author==author]
        texts=x.text.fillna("")
        style.append({"Автор":author,"Вопросы":int(texts.str.contains(r"\?",regex=True).sum()),"Восклицания":int(texts.str.contains("!",regex=False).sum()),"Смех":int(texts.str.contains(r"ахах|хаха|хех|лол|\)\)",case=False,regex=True).sum()),"КАПС":int(texts.str.contains(r"\b[A-ZА-ЯЁ]{3,}\b",regex=True).sum()),"Скобочки":int(texts.str.contains(r"\:\)|\;\)|\:\(|\)\)",regex=True).sum())})
    st.dataframe(pd.DataFrame(style),width="stretch",hide_index=True)

    st.subheader("8. Рекорды")
    longest=df.loc[df.word_count.idxmax()]
    busiest=df.groupby("day").size().idxmax()
    busiest_month=df.groupby("month").size().idxmax()
    st.write(f"**Самый активный день:** {busiest} — {int((df.day==busiest).sum())} сообщений")
    st.write(f"**Самый активный месяц:** {busiest_month}")
    st.write(f"**Самое длинное сообщение:** {longest.author}, {longest.date:%d.%m.%Y %H:%M} — {longest.word_count} слов")
    if len(gaps.dropna()):
        idx=gaps.idxmax()
        st.write(f"**Самое долгое ожидание следующего сообщения:** {fmt_seconds(gaps.loc[idx]*3600)}; далее написал(а) {df.loc[idx,'author']}")

    st.subheader("9. Тепловая карта и календарь")
    heat=df.pivot_table(index="weekday",columns="hour",values="author",aggfunc="count",fill_value=0)
    order=["Monday","Tuesday","Wednesday","Thursday","Friday","Saturday","Sunday"]
    heat=heat.reindex(order).fillna(0)
    heat.index=["Пн","Вт","Ср","Чт","Пт","Сб","Вс"]
    st.plotly_chart(px.imshow(heat,aspect="auto",labels=dict(x="Час",y="День недели",color="Сообщения"),title="Тепловая карта: день недели × час"),width="stretch")
    cal=df.groupby("day").size().reset_index(name="messages")
    cal["date"]=pd.to_datetime(cal.day)
    st.plotly_chart(px.scatter(cal,x=cal.date.dt.strftime("%G-W%V"),y=cal.date.dt.day, size="messages",color="messages",hover_data=["day"],title="Календарная активность (неделя и день месяца)"),width="stretch")

    st.subheader("10. Первые три месяца и последние три месяца")
    minp,maxp=df.date.min(),df.date.max()
    first_end=minp+pd.DateOffset(months=3)
    last_start=maxp-pd.DateOffset(months=3)
    first=df[df.date<first_end]
    last=df[df.date>=last_start]
    compare=pd.DataFrame([
        {"Период":"Первые 3 месяца","Сообщения":len(first),"Средняя длина (слов)":round(first.word_count.mean(),1) if len(first) else 0},
        {"Период":"Последние 3 месяца","Сообщения":len(last),"Средняя длина (слов)":round(last.word_count.mean(),1) if len(last) else 0}
    ])
    st.dataframe(compare,width="stretch",hide_index=True)
    if len(first)==0 or len(last)==0:
        st.caption("Сравнение первых и последних трёх месяцев ограничено: в одном из периодов нет сообщений.")
    st.caption("Инициатива и время ответа в сравнении периодов не выводятся, чтобы не показывать ненадёжный расчёт без отдельной проверки границ периодов.")

    st.subheader("11. Скачать обработанные данные")
    export=df[["author","date","text","word_count","char_count"]].copy()
    st.download_button("Скачать таблицу сообщений CSV",export.to_csv(index=False).encode("utf-8-sig"),"whatsapp_messages.csv" if whatsapp else "vk_chat_messages.csv","text/csv")
else:
    st.markdown("### Как начать")
    st.write("1. Экспортируйте чат WhatsApp или VK.\n2. Загрузите ZIP, TXT, HTML или CSV выше.\n3. Проверьте число сообщений, период, имена и вложения.\n4. Нажмите кнопку подтверждения — только после этого откроется аналитика.")
    st.warning("Важно: парсер распознаёт строки заголовков с датой и временем. Если формат вашего экспорта отличается, потребуется подстроить правило распознавания. До проверки распознавания статистика не считается.")
