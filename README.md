# RetailPrintGuard

RetailPrintGuard è un monorepo Python/React per acquisire in modo trasparente i
flussi di stampanti POS, RCH ed Epson, conservare le evidenze
originali, normalizzare i documenti, correlare le transazioni e applicare
regole antifrode deterministiche.

La priorità del progetto è il data plane: il relay TCP inoltra i byte in entrambe
le direzioni e non importa parser, API o database. La cattura usa una coda
limitata e uno spool locale; un guasto del control plane non deve trasformarsi
in una dipendenza sincrona della stampa.

## Incassi e chiusure

La dashboard usa la data di acquisizione del documento nel periodo selezionato.
Il primo importo somma scontrini commerciali e fatture completi dopo gli sconti.
Esclude preconti, gestionali, addebiti in camera identificati e ristampe. Per i
riscontri tra flusso e memoria fiscale usa la fonte economica scelta dalla
correlazione. RCH può indicare il totale senza specificare come è stato pagato.
Il dato va confrontato con gli effettivi movimenti di cassa e banca.

Il secondo importo somma le chiusure RCH con la sezione pagamenti leggibile e
le chiusure Epson Z o XZ, una volta per progressivo Z e dispositivo. Esclude
le letture intermedie X. Gli addebiti in camera indicati da RCH fanno parte di
questo totale. Le due colonne coprono fonti diverse e non vanno sommate.
Una chiusura può essere acquisita in un periodo successivo alle vendite.

## Pagamenti e ricerca

La proiezione settlements-1 rilegge le versioni attive dello storico senza alterare
le catture. Conta l’addebito solo per un documento completo con importo e con
entrambe le righe “Conto: Camera” seguita da un numero e “CORRISPETTIVO NON RISCOSSO”.
Il suffisso della camera può avere uno spazio prima della lettera. Gli addebiti
a zero euro entrano nel conteggio. Le chiusure rimangono un confronto separato.

Le quote di contanti e carta provengono dai pagamenti documentati. Per le copie
RCH si controllano il registratore, il riferimento, il tavolo o ordine e i totali.
Il resto si sottrae una volta dai contanti. Con progressivo discordante serve
anche un prodotto coincidente entro dieci secondi e l’abbinamento è segnalato.
I metodi residui restano separati. La ricerca usa l’ora italiana e consente di
scegliere emissione o acquisizione. Se l’emissione è assente, il filtro usa
l’acquisizione e il risultato mantiene l’indicazione di orario mancante.
Un tavolo suggerito da una comanda richiede prodotti in comune e un unico
tavolo compatibile. L’intervallo è di cinque minuti per un singolo prodotto
e fino a novanta minuti per più prodotti. Il collegamento è indicativo.

Il modulo in deploy/discord/settlement_report.py formatta i totali aggregati del
giorno civile italiano già presenti nell’API per il riepilogo di mezzanotte.
Per gli snapshot precedenti omette le voci assenti.

## Segnale delle comande

Per le Comande CUCINA il parser attende la pubblicazione di `.ready` dopo la
chiusura della sessione TCP. PIZZERIA mantiene l’avviso anticipato. Il comando
manuale resta immediato. Il log registra l’invio TCP. L’ascolto sul posto è
necessario per confermare che la stampante abbia emesso il suono.

> Stato della release 0.5.18. I test software sintetici coprono relay,
> spool, configurazione, import, correlazione, regole, modelli e API. Il collaudo
> su hardware reale, il confronto PCAP direct-vs-proxy e l'installazione sul
> target Debian 12 non sono ancora attestati da questo repository. Consultare
> [Limiti noti](docs/LIMITI_NOTI.md) prima di un go-live.

## Componenti

- `retailprintguard-proxy`: relay TCP byte-exact per route POS, RCH ed Epson, con
  isolamento per dispositivo e spool bidirezionale append-only;
- `retailprintguard-ingestion`: validazione e importazione asincrona degli
  spool, con retry e contratto di idempotenza;
- `retailprintguard-import`: import storico one-shot degli stessi formati;
- `retailprintguard-parser`: worker DB indipendente che applica parser nativi
  puri e bounded a ESC/POS e ai frame RCH realmente osservati, senza dipendenze
  dal relay; per i banner POS può usare OCR raster bounded nel solo control
  plane, conservando sempre RAW, offset e confidenza;
- `retailprintguard-correlate`: worker DB per correlazione deterministica, diff
  delle righe, episodi di vendita, ordini/eventi/snapshot, aggregazione delle
  chiusure fiscali e prezzi POS derivati con provenienza;
- la correlazione conserva separatamente progressivo proprio, suffisso RCH e
  riferimento commerciale e segnala in dashboard le riduzioni materiali tra
  baseline gestionale/preconto e chiusura, senza inventare codici non osservati;
- `retailprintguard-fraud`: worker DB per regole spiegabili e versionate, evidenze,
  storia alert e whitelist documentate;
- `retailprintguard-api`: API FastAPI versionate, autenticazione e RBAC;
- `retailprintguard-export`: creazione asincrona di PDF per documento e ZIP,
  con snapshot, manifesto di integrità e storico richieste;
- `retailprintguard-admin`: bootstrap interattivo e auditato del solo primo
  amministratore;
- `frontend/`: applicazione React/TypeScript in italiano, con temi persistenti
  Office professionale, Scuro, Unix old school e Hacker;
- `migrations/`: schema MariaDB/InnoDB versionato con Alembic.

## Principi di sicurezza e integrità

- i byte inoltrati non vengono decodificati o riscritti dal relay;
- ogni direzione mantiene sequenza, offset, timestamp, hash e stato di inoltro;
- i parser leggono soltanto job pubblicati e validati;
- gli input sono non fidati: niente `eval`, esecuzione di payload o
  deserializzazione arbitraria;
- i dati grezzi e i risultati interpretati restano distinti;
- le catene hash rendono le modifiche rilevabili, non impossibili: il sistema è
  **tamper-evident**, non “tamper-proof”;
- i segreti non appartengono alla configurazione YAML né al repository.

## Avvio per sviluppo

Per eseguire il frontend HTTPS su un host Docker esterno e usare il core già
installato sul server Debian, seguire la [guida al frontend separato](deploy/split/README.md).
Un solo file `site.conf` imposta l’IP e la porta web, l’indirizzo del core e i certificati.

```bash
python -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
python -m pytest -q
retailprintguard-proxy --config config/retailprintguard.example.yaml --check-config
```

L'esempio usa esclusivamente indirizzi RFC 5737 non instradabili. Prima di
avviare un listener occorre creare una configurazione locale autorizzata e
predisporre gli indirizzi sul server. La validazione non modifica la rete.

Per il frontend (richiede Node.js e pnpm disponibili nel PATH):

```bash
cd frontend
pnpm install --frozen-lockfile
pnpm lint
pnpm test
pnpm build
```

La procedura completa è in [QUICKSTART.md](QUICKSTART.md). Installazione,
permessi, unità systemd e reverse proxy sono descritti solo per gli artefatti
effettivamente presenti in [Installazione Debian](docs/INSTALLAZIONE_DEBIAN.md).

Un aggiornamento futuro del solo control plane, da un tag annotato approvato,
si esegue con un unico comando senza fermare i relay POS/RCH:

```bash
sudo /opt/retailprintguard/current/scripts/update_control_plane_from_git.sh \
  v<MAJOR>.<MINOR>.<PATCH> --repo /srv/RetailPrintGuard
```

Lo script rifiuta automaticamente release che cambiano il data plane. Dettagli,
bootstrap della prima esecuzione e recovery sono in
[Aggiornamento produzione](docs/AGGIORNAMENTO_PRODUZIONE.md).

## Struttura del monorepo

```text
RetailPrintGuard/
├── config/                  configurazione canonica e validata
├── frontend/                web application React/TypeScript
├── migrations/              migrazioni Alembic
├── src/retailprintguard/
│   ├── api/                 API e confine repository
│   ├── common/              configurazione e dominio condivisi
│   ├── correlation/         correlazione e diff
│   ├── db/                  modelli SQLAlchemy e sessioni
│   ├── fraud/               regole antifrode
│   ├── importer/            import storico
│   ├── ingestion/           adapter spool e worker
│   ├── parser/              parser nativi ESC/POS e RCH osservato
│   └── proxy/               relay e cattura locale
└── tests/                   test sintetici e di integrazione
```

## Documentazione

- [Esportazioni contabili PDF/ZIP](docs/ESPORTAZIONI_CONTABILI.md)
- [Rianalisi dello storico e sconti osservati](docs/RIANALISI_E_SCONTI.md)
- [Epson: relay trasparente e limiti di interpretazione](docs/EPSON_FISCAL.md)

- [Analisi iniziale](docs/ANALISI_INIZIALE.md)
- [Inventario del sistema](docs/SYSTEM_INVENTORY.md)
- [Valutazione dell'incidente](docs/INCIDENT_ASSESSMENT.md)
- [Matrice delle evidenze](docs/EVIDENCE_MATRIX.md)
- [Analisi della causa](docs/ROOT_CAUSE_ANALYSIS.md)
- [Architettura](docs/ARCHITETTURA.md)
- [Flusso dati rilevato](docs/DATA_FLOW_AS_IS.md)
- [Flusso dati corretto](docs/DATA_FLOW_TO_BE.md)
- [Decisione sul trasporto](docs/ARCHITECTURE_DECISION_TRANSPORT.md)
- [Configurazione dispositivi](docs/CONFIGURAZIONE.md)
- [Formato spool](docs/FORMATO_SPOOL.md)
- [Database ed ER](docs/DATABASE.md)
- [Modello database e integrità](docs/DATABASE_MODEL.md)
- [Progettazione dei parser](docs/PARSER_DESIGN.md)
- [API e RBAC](docs/API.md)
- [Web application](docs/WEB_APPLICATION.md)
- [Correlazione, alert e regole](docs/ALERT_E_REGOLE.md)
- [Episodi di vendita e riduzione dei falsi positivi](docs/ANTIFRODE_EPISODI_VENDITA.md)
- [Modello antifrode](docs/FRAUD_DETECTION_MODEL.md)
- [Importazione storica](docs/IMPORT_STORICO.md)
- [Importazione DGFE e memoria fiscale RCH](docs/RCH_DGFE_IMPORT.md)
- [Migrazione dai proxy standalone](docs/MIGRAZIONE_DA_LEGACY.md)
- [Guida operativa](docs/OPERATIONS.md)
- [Installazione Debian](docs/INSTALLAZIONE_DEBIAN.md)
- [Aggiornamento e rollback produzione](docs/AGGIORNAMENTO_PRODUZIONE.md)
- [Backup, restore e disaster recovery](docs/BACKUP_RESTORE_DR.md)
- [Aggiornamento parser](docs/AGGIORNAMENTO_PARSER.md)
- [Sicurezza](docs/SECURITY.md)
- [Security review](docs/SECURITY_REVIEW.md)
- [Troubleshooting](docs/TROUBLESHOOTING.md)
- [Decisioni architetturali](docs/ADR.md)
- [Rapporto test](docs/TEST_REPORT.md)
- [Piano test](docs/TEST_PLAN.md)
- [Piano deployment](docs/DEPLOYMENT_PLAN.md)
- [Piano rollback](docs/ROLLBACK_PLAN.md)
- [Questioni aperte](docs/OPEN_ISSUES.md)
- [Validazione finale](docs/FINAL_VALIDATION_REPORT.md)
- [Limiti noti](docs/LIMITI_NOTI.md)
- [Registro modifiche](CHANGELOG.md)

## Provenienza e migrazione

Il progetto integra concetti e formati dei repository esistenti
`commercialRCHproxy` e `printproxy`, senza sostituirli implicitamente. Gli
adapter storici sono read-only. La migrazione deve essere eseguita per route,
con rollback pronto e verifica byte-exact su dati sintetici autorizzati.

I due progetti standalone sono stati congelati e archiviati in sola lettura il
13 agosto 2026:

- `commercialRCHproxy` release finale `v0.3.0`, commit
  `7bb17f81276144c2ae4a255066f8e4dfa0241478`;
- `printproxy` tag finale `standalone-final-2026-08-13`, commit
  `1291b847ce589c4a336369ccd81165b702035dba` (la release applicativa resta
  `v3.0.0`).

Entrambi restano software autonomi utilizzabili per audit e rollback
controllato; ogni sviluppo futuro avviene qui. `printproxy` conserva
autorevolmente il RAW storico client→stampante, mentre il reverse storico è
solo metadata/preview e può essere troncato. Il nuovo spool canonico conserva
entrambe le direzioni integralmente per i nuovi job.

## Licenza

MIT, vedere [LICENSE](LICENSE).
