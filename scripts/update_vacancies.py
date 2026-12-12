#!/usr/bin/env python3
"""
IT vakanču atjaunošana no data.gov.lv (NVA datu kopa "Vakances").

Soļi:
  1. Caur CKAN API atrod šodienas CSV saiti (faila nosaukumā ir datums).
  2. Lejupielādē un nolasa CSV.
  3. Paņem visas vakances ar kategoriju "Informācijas tehnoloģijas / Telekomunikācijas".
  4. Citās kategorijās atlasa "aizdomīgus" amatus (atslēgvārdi) un ļauj Claude
     izlemt, vai tas tiešām ir IT darbs. Lēmumi tiek saglabāti kešā
     (data/ai_cache.json), tāpēc katrs amata nosaukums modelim tiek sūtīts tikai vienreiz.
  5. Izmet vakances, kuru pieteikšanās termiņš ir beidzies.
  6. Saglabā docs/data/vacancies.json, ko nolasa web lapa.

Lietošana:
  python scripts/update_vacancies.py                 # lejupielādē no data.gov.lv
  python scripts/update_vacancies.py --csv fails.csv # izmanto lokālu failu (testēšanai)
  python scripts/update_vacancies.py --no-ai         # bez Claude API

Vide:
  ANTHROPIC_API_KEY  – Claude API atslēga (ja nav, MI solis tiek izlaists)
  CLAUDE_MODEL       – modelis (noklusējums: claude-haiku-5-5)
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import sys
import urllib.request
from datetime import datetime, date
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
CACHE_FILE = ROOT / "data" / "ai_cache.json"
SEEN_FILE = ROOT / "data" / "seen.json"
OUTPUT_FILE = ROOT / "docs" / "data" / "vacancies.json"
EMPLOYER_CACHE_FILE = ROOT / "data" / "employers.json"

CKAN_URL = "https://data.gov.lv/dati/api/3/action/package_show?id=vakances"
DATASET_PAGE = "https://data.gov.lv/dati/lv/dataset/vakances"
# Darba devēju nosaukumu avoti (tiek meklēti pa kārtai, līdz visi numuri atrasti):
# (URL, reģ. nr. kolonna, nosaukuma kolonna)
EMPLOYER_SOURCES = [
    # Uzņēmumu reģistrs
    (
        "https://data.gov.lv/dati/dataset/4de9697f-850b-45ec-8bba-61fa09ce932f/"
        "resource/25e80bf3-f107-4ab4-89ef-251b5b9374e9/download/register.csv",
        "regcode", "name",
    ),
    # Publisko personu un iestāžu saraksts (pašvaldības, ministrijas, valsts iestādes)
    (
        "https://data.gov.lv/dati/dataset/2e4926ea-8648-44e6-9227-3cb20604ec31/"
        "resource/190ba502-08d1-4c4c-b1b9-b58299bf9a9f/download/ppi_public_persons_institutions.csv",
        "registrationNumber", "name",
    ),
]
IT_CATEGORY_PREFIX = "Informācijas tehnoloģijas"
TZ = ZoneInfo("Europe/Riga")
DEFAULT_MODEL = "claude-haiku-5-5"
BATCH_SIZE = 40

# Plašs priekšfiltrs: tikai šie amati no citām kategorijām tiek sūtīti Claude.
# Kļūdaini trāpījumi (piem., "ELEKTROTĪKLU DISPEČERS") nav problēma – tos noraida modelis.
CANDIDATE_RE = re.compile(
    r"INFORM|DATOR|DATU|PROGRAMM|SISTĒM|SKAITĻO|TELEKOM|TELESAKAR|TĪKL|KIBER|"
    r"\bIT\b|\bIKT\b|DIGITĀL|TĪMEKĻ|ANALĪTIĶ|TESTĒTĀJ|ELEKTRONIK|DEVOPS|"
    r"IZSTRĀDĀTĀJ|ARHITEKTS \(IT|LIETOTNE|SERVER",
    re.IGNORECASE,
)

HTTP_HEADERS = {"User-Agent": "it-vakances/1.0 (+github actions)"}


# ---------------------------------------------------------------- lejupielāde

def http_get(url: str, timeout: int = 60) -> bytes:
    req = urllib.request.Request(url, headers=HTTP_HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def find_csv_url() -> str:
    """Atrod jaunāko CSV resursu datu kopā 'vakances'."""
    meta = json.loads(http_get(CKAN_URL))
    if not meta.get("success"):
        raise RuntimeError("CKAN API neatgrieza success=true")
    resources = [
        r for r in meta["result"].get("resources", [])
        if (r.get("format") or "").upper() == "CSV" or r.get("url", "").lower().endswith(".csv")
    ]
    if not resources:
        raise RuntimeError("Datu kopā nav atrasts CSV resurss")
    resources.sort(key=lambda r: r.get("last_modified") or r.get("created") or "", reverse=True)
    return resources[0]["url"]


def load_rows(csv_bytes: bytes) -> list[dict]:
    text = csv_bytes.decode("utf-8-sig")
    return list(csv.DictReader(io.StringIO(text)))


# ---------------------------------------------------------------- palīgfunkcijas

def to_float(value: str) -> float | None:
    try:
        return float(value) if value not in ("", None) else None
    except ValueError:
        return None


def to_date(value: str) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


def load_json(path: Path, default):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return default


def save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def normalize_title(title: str) -> str:
    return re.sub(r"\s+", " ", title).strip().upper()


# ---------------------------------------------------------------- Claude

SYSTEM_PROMPT = """Tu klasificē Latvijas darba vakanču amatu nosaukumus.
Uzdevums: katram nosaukumam izlemt, vai tas ir darbs informācijas tehnoloģiju vai
telekomunikāciju jomā (programmēšana, IT sistēmu administrēšana un uzturēšana,
datortīkli, IT/informācijas sistēmu drošība, sistēmanalīze, datu bāzes, datu analītika
ar IT rīkiem, IT projektu un IT struktūrvienību vadība, telekomunikāciju inženierija).
NAV IT: elektroenerģētika, elektrotīkli, siltumapgāde, ūdens/kanalizācijas tīkli,
bibliotēku darbs, finanšu vai uzvedības analītiķi, datu ievade, TV/radio programmas,
izglītības programmas.
Atbildi TIKAI ar JSON masīvu tādā pašā secībā kā ievade:
[{"i": 0, "it": true}, {"i": 1, "it": false}, ...]"""


def classify_with_claude(titles: list[str], model: str) -> dict[str, bool]:
    import anthropic  # importē tikai tad, ja vajag

    client = anthropic.Anthropic()
    results: dict[str, bool] = {}
    for start in range(0, len(titles), BATCH_SIZE):
        batch = titles[start:start + BATCH_SIZE]
        listing = "\n".join(f"{i}: {t}" for i, t in enumerate(batch))
        msg = client.messages.create(
            model=model,
            max_tokens=2000,
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": listing}],
        )
        text = "".join(b.text for b in msg.content if b.type == "text")
        match = re.search(r"\[.*\]", text, re.DOTALL)
        if not match:
            print(f"  ! Neizdevās nolasīt modeļa atbildi: {text[:200]}", file=sys.stderr)
            continue
        for item in json.loads(match.group(0)):
            idx = item.get("i")
            if isinstance(idx, int) and 0 <= idx < len(batch):
                results[batch[idx]] = bool(item.get("it"))
    return results


# ---------------------------------------------------------------- galvenā loģika

def load_employer_names(regs: set[str]) -> dict[str, str]:
    """Atgriež {reģ. nr.: uzņēmuma nosaukums}. Trūkstošos meklē Uzņēmumu reģistra datos un kešo."""
    names: dict[str, str] = load_json(EMPLOYER_CACHE_FILE, {})
    missing = {r for r in regs if r and r not in names}
    if not missing:
        return names
    for url, code_col, name_col in EMPLOYER_SOURCES:
        if not missing:
            break
        print(f"Meklē {len(missing)} darba devēju nosaukumus: {url.rsplit('/', 1)[-1]}")
        req = urllib.request.Request(url, headers=HTTP_HEADERS)
        with urllib.request.urlopen(req, timeout=600) as resp:
            reader = csv.DictReader(
                io.TextIOWrapper(resp, encoding="utf-8-sig", newline=""), delimiter=";"
            )
            for row in reader:
                code = (row.get(code_col) or "").strip()
                name = (row.get(name_col) or "").strip()
                if code in missing and name:
                    names[code] = name
                    missing.discard(code)
                    if not missing:
                        break
    for code in missing:
        names[code] = ""  # nav atrasts – netiek meklēts atkārtoti (dzēst ierakstu data/employers.json, lai mēģinātu no jauna)
    save_json(EMPLOYER_CACHE_FILE, dict(sorted(names.items())))
    return names


def build_vacancy(row: dict, source: str, first_seen: str, employers: dict[str, str]) -> dict:
    s_from = to_float(row.get("Alga_no", ""))
    s_to = to_float(row.get("Alga_lidz", ""))
    top = max([v for v in (s_from, s_to) if v is not None], default=None)
    # NVA datos mazas summas (< 100) ir stundas likme
    unit = "€/h" if top is not None and top < 100 else "€/mēn."
    hours = row.get("Darba_stundas_nedela", "")
    return {
        "id": row["Vakances_Nr"],
        "title": row["Vakances_nosaukums"].strip(),
        "category": row["Vakances_kategorija"],
        "employer_reg": row.get("Iestades_registracijas_numurs", ""),
        "employer_name": employers.get(row.get("Iestades_registracijas_numurs", "").strip(), ""),
        "salary_from": s_from,
        "salary_to": s_to,
        "salary_unit": unit,
        "load": row.get("Slodzes_tips", ""),
        "work_time": row.get("Darba_laika_veids", ""),
        "hours_week": int(hours) if hours.isdigit() and int(hours) > 0 else None,
        "deadline": row.get("Pieteiksanas_termins", ""),
        "updated": row.get("Aktualizacijas_datums", ""),
        "location": row.get("Vieta", "").strip(),
        "url": row.get("Vakances_paplasinats_apraksts", ""),
        "source": source,          # "kategorija" vai "mi"
        "first_seen": first_seen,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", help="lokāls CSV fails (lejupielādes vietā)")
    ap.add_argument("--no-ai", action="store_true", help="neizmantot Claude API")
    args = ap.parse_args()

    today = datetime.now(TZ).date()
    model = os.environ.get("CLAUDE_MODEL") or DEFAULT_MODEL

    if args.csv:
        csv_url = Path(args.csv).name
        rows = load_rows(Path(args.csv).read_bytes())
    else:
        csv_url = find_csv_url()
        print(f"CSV: {csv_url}")
        rows = load_rows(http_get(csv_url, timeout=120))
    print(f"Nolasītas {len(rows)} vakances")

    # 1) oficiālā IT kategorija
    official = [r for r in rows if r["Vakances_kategorija"].startswith(IT_CATEGORY_PREFIX)]

    # 2) kandidāti no citām kategorijām
    others = [r for r in rows if not r["Vakances_kategorija"].startswith(IT_CATEGORY_PREFIX)]
    candidates = [r for r in others if CANDIDATE_RE.search(r["Vakances_nosaukums"])]

    cache: dict = load_json(CACHE_FILE, {})
    unknown = sorted({
        normalize_title(r["Vakances_nosaukums"]) for r in candidates
    } - set(cache))

    use_ai = not args.no_ai and bool(os.environ.get("ANTHROPIC_API_KEY"))
    if unknown and use_ai:
        print(f"Claude ({model}) klasificē {len(unknown)} jaunus amatu nosaukumus…")
        decided = classify_with_claude(unknown, model)
        for title, is_it in decided.items():
            cache[title] = {"it": is_it, "model": model, "date": today.isoformat()}
        save_json(CACHE_FILE, dict(sorted(cache.items())))
    elif unknown:
        print(f"MI solis izlaists ({len(unknown)} nosaukumi paliek neklasificēti)")

    ai_found = [
        r for r in candidates
        if cache.get(normalize_title(r["Vakances_nosaukums"]), {}).get("it")
    ]

    # 3) darba devēju nosaukumi no Uzņēmumu reģistra
    regs = {r.get("Iestades_registracijas_numurs", "").strip() for r in official + ai_found}
    employers = load_employer_names(regs)

    # 4) "jaunums" – kad vakanci redzējām pirmo reizi
    seen: dict = load_json(SEEN_FILE, {})
    vacancies = []
    for source, group in (("kategorija", official), ("mi", ai_found)):
        for r in group:
            deadline = to_date(r.get("Pieteiksanas_termins", ""))
            if deadline and deadline < today:
                continue  # termiņš beidzies
            vid = r["Vakances_Nr"]
            seen.setdefault(vid, today.isoformat())
            vacancies.append(build_vacancy(r, source, seen[vid], employers))

    active_ids = {v["id"] for v in vacancies}
    seen = {k: v for k, v in seen.items() if k in active_ids}  # neaudzē failu bezgalīgi
    save_json(SEEN_FILE, dict(sorted(seen.items())))

    vacancies.sort(key=lambda v: (v["updated"], v["id"]), reverse=True)
    output = {
        "updated_at": datetime.now(TZ).isoformat(timespec="minutes"),
        "source_csv": csv_url,
        "dataset_page": DATASET_PAGE,
        "total_rows": len(rows),
        "count_category": sum(v["source"] == "kategorija" for v in vacancies),
        "count_ai": sum(v["source"] == "mi" for v in vacancies),
        "model": model if use_ai else None,
        "vacancies": vacancies,
    }
    save_json(OUTPUT_FILE, output)
    print(
        f"Saglabātas {len(vacancies)} IT vakances "
        f"({output['count_category']} pēc kategorijas, {output['count_ai']} atrada MI) → {OUTPUT_FILE}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
