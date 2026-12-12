# IT vakances no data.gov.lv

Statiska web lapa, kas rāda NVA reģistrētās vakances informācijas tehnoloģiju jomā.
Dati nāk no atvērto datu kopas [“Vakances”](https://data.gov.lv/dati/lv/dataset/vakances).
Tos atjauno GitHub Actions reizi dienā vai pēc pieprasījuma.

## Kā tas strādā

1. `scripts/update_vacancies.py` caur CKAN API atrod šodienas CSV failu un to lejupielādē.
2. Skripts paņem visas vakances ar kategoriju **“Informācijas tehnoloģijas / Telekomunikācijas”**.
3. Citās kategorijās NVA bieži ievieto arī IT amatus, piemēram, *Sistēmanalītiķis* (“Valsts pārvalde”) vai
   *Informācijas sistēmu uzturētājs* (“Vadība / Administrēšana”). Tādus amatus vispirms atlasa
   atslēgvārdu filtrs. Pēc tam **Claude** izlemj, vai tas tiešām ir IT darbs.
   Lēmumi tiek glabāti failā `data/ai_cache.json`, tāpēc katru amata nosaukumu modelim sūta tikai vienreiz.
   Ikdienā tas nozīmē dažus API izsaukumus mēnesī.
4. Vakances ar beigušos pieteikšanās termiņu tiek izmestas. Rezultāts tiek saglabāts failā
   `docs/data/vacancies.json`.
5. `docs/index.html` nolasa šo JSON un ļauj meklēt, filtrēt un kārtot.

## Uzstādīšana (apm. 10 min)

1. Izveido jaunu GitHub repozitoriju un ieliec tajā šīs mapes saturu
   (VS Code: *Source Control → Publish to GitHub*).
2. **Settings → Secrets and variables → Actions → New repository secret**
   - nosaukums: `ANTHROPIC_API_KEY`, vērtība: tava Claude API atslēga.
   - (pēc izvēles) cilnē *Variables* pievieno `CLAUDE_MODEL`, ja vēlies citu modeli
     (noklusējums: `claude-haiku-5-5`).
3. **Settings → Actions → General → Workflow permissions** → atzīmē *Read and write permissions*.
4. **Settings → Pages** → *Deploy from a branch* → `main`, mape `/docs`.
5. **Actions → “Atjaunot IT vakances” → Run workflow.** Pēc pirmā palaišanas lapa būs pieejama:
   `https://<lietotājs>.github.io/<repozitorijs>/`.

## Atjaunošana

- **Automātiski:** katru dienu 04:17 UTC (`.github/workflows/update.yml`, rinda `cron`).
- **Manuāli:** poga **“↻ Atjaunot tagad”** lapas augšā atver GitHub Actions.
  Tur jāspiež *Run workflow* un pēc ~1 min jāpārlādē lapa.
  Ja lapa nav izvietota uz `github.io`, failā `docs/index.html` jāieraksta `REPO = "lietotajs/repozitorijs"`.

## Lokāla palaišana (VS Code terminālī)

```bash
pip install -r requirements.txt
export ANTHROPIC_API_KEY=sk-ant-...        # Windows PowerShell: $env:ANTHROPIC_API_KEY="sk-ant-..."
python scripts/update_vacancies.py         # vai: --csv vakances.csv --no-ai
python -m http.server -d docs 8000         # atver http://localhost:8000
```

## Pielāgošana

- **Kuri amati tiek sūtīti Claude:** regulārā izteiksme `CANDIDATE_RE` skriptā.
- **Ko modelis uzskata par IT:** `SYSTEM_PROMPT` skriptā.
- **Kļūdains lēmums:** labo vai izdzēs attiecīgo ierakstu failā `data/ai_cache.json`.
  Izdzēsts ieraksts nākamajā palaišanā tiks klasificēts no jauna.
- **Cik dienas vakance skaitās “jauna”:** `NEW_DAYS` failā `index.html`.

Piezīmes: datu kopā ir darba devēja reģistrācijas numurs, bet nav nosaukuma.
Ja alga ir mazāka par 100, tā tiek rādīta kā stundas likme.
