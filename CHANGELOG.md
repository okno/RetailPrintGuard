# Changelog

Tutte le modifiche rilevanti sono documentate in questo file. Il progetto segue
la struttura di Keep a Changelog.

## [Unreleased]

## [0.5.18] — 2026-12-23

- Il parser Epson 1.2.0 riconosce gli sconti di tipo 3 sulla singola riga.
  Sottrae lo sconto una sola volta anche quando la quantità supera una unità.
  Verifica importi, pagamento e risposta fiscale prima di includere la vendita.
  Il controllo antifrode verifica ogni sconto rispetto alla riga di competenza.

## [0.5.17] — 2026-12-23

- La dashboard separa contanti, carta e bancomat dagli addebiti in camera.
  Importi netti e conteggi sono calcolati sui documenti del periodo.
- La ricerca per camera, tavolo, documento, orario e pagamento mostra anche i
  collegamenti e segnala i tavoli probabili. Il dettaglio conserva il dato originale.
- Il riepilogo di mezzanotte usa gli stessi aggregati, senza indicare camere o ospiti.

## [0.5.16] — 2026-12-22

- La dashboard confronta gli importi degli scontrini e delle fatture con le
  chiusure di turno del periodo. Indica gli addebiti in camera RCH compresi
  nelle chiusure e distingue importi nulli, dati assenti e report esclusi.
- Per le stampanti Comande del reparto CUCINA il parser attende la chiusura
  della sessione di stampa prima del segnale. Gli altri reparti conservano
  l’avviso anticipato. La scansione prosegue anche oltre le prime 512 cartelle.

## [0.5.15] — 2026-12-22

- In **Dispositivi**, gli amministratori possono impostare il beeper di ogni
  stampante Comande e provare una sequenza senza generare una comanda.
  La versione all-in-one e il frontend Docker usano gli stessi profili.
  La migrazione `6d2a19c84b0e` aggiunge la tabella `beeper_profiles`.

## [0.5.11] — 2026-11-24

### Added

- La dashboard mostra i coperti osservati nel periodo, contando ogni vendita
  correlata una sola volta. Usa il numero esplicito POS e, in sua assenza, la
  quantità `Coperto` sul documento RCH completo. Ristampe, documenti incompleti
  e prove non correlate restano fuori dal totale; le incertezze sono visibili.

### Fixed

- La rivalutazione delle regole antifrode archivia con evidenza e cronologia le
  vecchie segnalazioni aperte sulla stessa correlazione. Gli sconti di subtotale
  Epson interpretati come articoli negativi vengono riclassificati solo quando
  la prova corrente conferma che sono sconti riconciliati.

## [0.5.10] — 2026-11-24

### Fixed

- La regola sugli articoli a valore nullo o negativo esclude gli sconti di
  subtotale Epson strutturati e riconciliati, senza nascondere gli articoli
  effettivamente anomali o gli sconti superiori al 90%.
- Gli sconti Epson SOAP sono riconciliati con il totale fiscale e i pagamenti
  confermati nella risposta del dispositivo anche senza una riga `TOTALE` nel
  comando; le segnalazioni oltre il 90% coprono anche questo formato.

## [0.5.9] — 2026-11-24

### Fixed

- La rivalutazione antifrode gestisce le righe storiche prive di descrizione,
  ammesse dal modello dei documenti, senza interrompere il ricalcolo.

## [0.5.8] — 2026-11-24

### Added

- Gli scontrini fiscali Epson riconosciuti dal flusso SOAP entrano nei Documenti
  con articoli, sconti, pagamenti e identificativo fiscale, se la risposta del
  dispositivo conferma la stampa e gli importi sono riconciliati.
- Scontrini con `Tavolo:` e `Ordine:` sono classificati rispettivamente come
  consumazione in sede e asporto; la dashboard divide le quantità nette di BAR,
  CUCINA e PIZZERIA e conserva una voce per i casi indeterminati.
- Gli sconti stampati superiori al 90% generano una segnalazione critica solo
  quando imponibile, sconto e totale sono aritmeticamente coerenti.

### Changed

- Parser RCH, ESC/POS ed Epson versionati per il ricalcolo append-only dei
  documenti storici, senza alterare i flussi RAW acquisiti.

## [0.5.7] — 2026-11-23

### Added

- La dashboard mostra data e ora del primo e dell'ultimo documento acquisito
  nel periodo selezionato, compreso l'intero storico.

### Fixed

- Il totale dei report RCH di fine turno somma le voci monetarie osservate
  pertinenti, senza usare soltanto l'ultimo importo stampato.

## [0.5.6] — 2026-11-21

### Fixed

- La ricerca nella pagina Documenti permette di scegliere il dispositivo per nome,
  conserva il filtro nei link e azzera la paginazione al cambio di selezione.

## [0.5.5] — 2026-11-19

### Added

- Parser passivo EpsonFpMate SOAP/HTTP: rapporti X/Z/XZ nel modello documentale
  comune a RCH, totale giornaliero distinto dalle vendite e offset RAW delle
  evidenze. DirectIO e aperture cassetto restano comandi tecnici, non scontrini.
- Messaggi Epson non supportati conservati come evidenze RAW; nessuna deduzione
  di vendite, pagamenti o intestazioni dai comandi di configurazione.

### Operations

- Confermato per la prossima distribuzione nginx in ascolto su `0.0.0.0:8081`,
  come già previsto dal template e richiesto in produzione. Non ripristinare
  durante il deploy un precedente binding specifico del sito.

### Changed

- Intestazioni configurate mostrate con i soli contenuti in webapp, anteprima,
  TXT e nuovi PDF: rimosse le diciture di configurazione. Provenienza strutturata
  conservata nei metadati; renderer PDF `2.0.1`, archivi già prodotti immutati.

## [0.5.4] — 2026-10-18

### Added

- Rianalisi dell'intero storico avviabile dalla webapp, con avanzamento,
  ripresa, risultati immutabili e rapporto scaricabile JSON/CSV.
- Vista degli sconti con documenti di origine, etichette osservate e verifica
  aritmetica distinta dall'autorizzazione e dalla correlazione fiscale.
- Lock condiviso dei processi di analisi per coordinare la rianalisi storica
  con parser, correlazione e antifrode ordinari.
- Esportazione degli ultimi dieci documenti completi validi, ordinati per
  acquisizione e congelati nello storico con quantità effettiva.
- Apertura degli archivi dalla webapp, elenco paginato e presentazione di un PDF
  alla volta prima del download ZIP; anteprime dai byte originali verificati,
  anche per archivi precedenti, senza rigenerare o modificare i file conservati.

### Fixed

- Le righe quantità/prezzo unitario RCH confermate dalla riga articolo
  successiva non vengono più conteggiate come un secondo articolo.
- Dashboard e navigazione usano la stessa classificazione documentale degli
  archivi; dati assenti nel periodo e copertura storica sono espliciti.
- Totali degli sconti dipendenti osservati separati dai casi generici e dai
  totali vincolati alla presenza di una correlazione fiscale.

## [0.5.3] — 2026-10-18

### Fixed

- Selezione PDF condivisa e versionata: risposte dispositivo, comandi tecnici,
  corpi vuoti e frammenti privi di contenuto documentale restano evidenze
  consultabili e non vengono esportati come scontrini.
- Archivi distinti per documenti completi e documenti parziali da verificare;
  appartenenza, motivi di esclusione e copertura temporale congelati nella richiesta.
- Esportazione dell’intero storico senza estremi temporali artificiali e nomi ZIP
  basati sulla copertura effettiva; date osservate e di acquisizione distinte.
- Storico degli archivi precedenti conservato e riconoscibile come selezione
  non filtrata; nessuna cancellazione o modifica delle evidenze originarie.
- Timestamp delle voci dei nuovi ZIP ricavati dalle date congelate, con limiti
  del formato dichiarati; ricostruzione degli archivi legacy invariata.
- Lettura coerente delle versioni legacy con intestazione SQL NULL o JSON null.
- Pulizia dei delimitatori OCR con scansione progressiva, per evitare rallentamenti
  sui tag malformati senza modificare il testo degli scontrini esistenti.

## [0.5.2] — 2026-10-17

### Changed

- PDF singoli e ZIP riproducono esclusivamente la vista web Scontrino, con
  testo monospaziato, colonne e righe vuote conservati; nessun titolo tecnico,
  dato aggiuntivo o piè di pagina inserito dal renderer.
- Proiezione dello scontrino condivisa tra API, anteprima web ed esportazione;
  renderer `2.0.0` con font Unicode incorporato.
- Nomi PDF con data e numero disponibile del documento; gli ZIP aggiungono un
  progressivo univoco. Numeri mancanti e date di acquisizione restano espliciti.
- Archivi già pubblicati, documenti e RAW originali conservati immutati.

## [0.5.1] — 2026-10-17

### Fixed

- Ingestione dello spool storico dopo un cambio IP tramite alias espliciti dei
  target precedenti, usati solo per riconoscere le evidenze archiviate e mai
  per aprire listener o connessioni proxy.
- Renderer PDF `1.4.1`: intestazioni lunghe misurate con il font effettivo e
  mandate a capo entro i margini; gli archivi già pubblicati restano immutati.

## [0.5.0] — 2026-10-17

### Added

- Esportazioni per intervallo di date e dispositivo, con un PDF per documento,
  archivio ZIP verificabile, snapshot immutabile e storico persistente.
- Worker export dedicato, recupero dopo riavvio, autorizzazione ADMIN/AUDITOR,
  limiti espliciti e backup degli archivi derivati.
- Relay Epson opzionale con cattura RAW bidirezionale e parser conservativo
  `opaque_raw`: la semantica fiscale richiede validazione del protocollo reale.

### Changed

- Nomi dei dispositivi nella UI letti dalla configurazione persistita.
- Porte Epson aggiuntive opzionali sullo stesso dispositivo e nello stesso
  processo di cattura, senza duplicare lo storico.
- Migrazione solo additiva per le richieste di esportazione; documenti e RAW
  storici conservati.

## [0.4.9] — 2026-08-26

### Added

- importatore Linux append-only per export XML V11 di dettaglio DGFE e memoria
  riepilogo prodotti da RCH XTools, con XML originale, SHA-256, progressivi,
  matricola RT, timestamp fiscale, righe, modificatori, pagamenti e intestazione;
- wrapper operativo `import_rch_memory.sh`, validazione predefinita e import
  esplicito con backup/lock, più download Web auditato dell'XML originale.
- companion Windows `Acquire-RchDgfeExport.ps1` per avviare facoltativamente
  XTools, rilevare export nuovi e stabili, verificare radice/versione/matricola
  e produrre copie byte-identiche, SHA-256 e manifest in un outbox privato.
- dashboard per periodo con quantità nette delle righe prodotto di BAR, CUCINA
  e PIZZERIA e totale in euro degli sconti dipendenti osservati al 30%, senza
  duplicare la stessa vendita tra flusso RCH, copia gestionale ed export DGFE.

### Changed

- correlazione DGFE/stream basata su identità fiscale forte: entrambe le fonti
  restano consultabili, mentre totali, pagamenti e righe sono conteggiati una
  sola volta; eventuali divergenze restano evidenziate nel diff della vendita.
- motore antifrode `rpg-fraud-1.4.0`: uno sconto dipendenti viene giustificato
  soltanto se ogni riduzione osservata vale esattamente il 30% della propria
  riga prodotto, i totali quadrano al centesimo e non esistono rimozioni,
  variazioni di quantità/prezzo o conflitti tra evidenze; gli alert indipendenti
  restano operativi e quelli economici pregressi sono chiusi append-only.

### Security

- parser XML bounded e fail-closed: DTD/entity vietate, nessun accesso rete,
  limiti di dimensione/nodi/profondità/testo e nessuna dichiarazione di firma
  valida senza una trust chain configurata; nessun comando viene inviato alla
  RCH e nessun componente proxy/sniffer è stato modificato.
- il companion Windows non automatizza clic, non conosce indirizzi di cassa e
  non apre socket: la scelta `Letture DGFE -> Export V11 XML` resta un'azione
  esplicita dell'operatore nell'interfaccia ufficiale XTools.

## [0.4.8] — 2026-08-21

### Added

- intestazione RCH strutturata e versionata con insegna, ragione sociale,
  indirizzo, telefono, codice fiscale e partita IVA, disponibile nel dettaglio
  Web, nella tabella Documenti e nei derivati TXT, JSON e PDF;
- provenienza esplicita `RCH_PRINTED_HEADER` per i valori realmente osservati
  nel flusso e `DEVICE_METADATA_CONFIGURED` per il fallback amministrativo del
  dispositivo quando l'intestazione viene generata internamente dalla RCH.

### Changed

- parser RCH `1.6.0` e renderer PDF `1.4.0`; le righe dell'intestazione restano
  nel testo normalizzato e negli span RAW, ma non diventano righe economiche;
- l'intestazione segue la versione parser attiva e il rollback interpretativo,
  senza sovrascrivere le versioni precedenti né alterare il RAW.

### Fixed

- i derivati leggibili non duplicano un'intestazione già osservata nel corpo;
  il PDF manda a capo anche i metadati lunghi invece di tagliarli.

## [0.4.7] — 2026-08-21

### Added

- tipi documentali autonomi `SHIFT_END_REPORT` (“REPORT DI FINE TURNO”) e
  `INVOICE` (“FATTURA”), disponibili in parser RCH, filtri, dashboard, WebUI e
  PDF; il riconoscimento fattura richiede un'intestazione o un numero documento
  forte e non scatta sulla riga aggregata “Fatture” di un report;
- campi versionati separati per ora applicativa, ora del footer e seriale RCH,
  con precisione/provenienza, scarto fra i due orologi e acquisizione server
  mantenuta distinta; un seriale configurato è dichiarato esplicitamente come
  metadato non osservato sul flusso;
- contatori dashboard per report di fine turno e fatture, e identità RCH
  completa anche nella tabella Documenti.

### Changed

- parser RCH `1.5.0`, correlatore `rpg-correlation-1.5.0`, motore antifrode
  `rpg-fraud-1.3.0` e renderer PDF `1.3.0`;
- report di fine turno e fatture restano evidenze amministrative ma sono
  esclusi da ordini, attribuzione prezzi e alert di vendita; un reparse che
  corregge una precedente classificazione gestionale ritira correlazioni e
  alert derivati in modo append-only, senza eliminare documenti o cronologia;
- i frammenti `INCOMPLETE` privi di righe, identità vendita, importi o pagamenti
  non compaiono più nelle viste operative predefinite; restano nel database,
  nel RAW e nelle viste tecniche esplicite per audit.

### Fixed

- evitata la sovrapposizione fra ora applicativa stampata e orologio interno
  della RCH: quando il footer non transita nel flusso viene mostrato come non
  osservato, senza sostituirlo con l'ora server;
- timeline, ordini e ricerca operativi non mostrano più proiezioni vendita
  obsolete appartenenti a report/fatture riclassificati; lo storico rimane
  consultabile e tamper-evident.

## [0.4.6] — 2026-08-20

### Fixed

- concede esclusivamente all'API la capability `CAP_NET_RAW`, necessaria al
  monitor ICMP delle stampanti quando il servizio usa `NoNewPrivileges`; gli
  altri servizi, inclusi proxy e worker, mantengono il bounding set vuoto.

## [0.4.5] — 2026-08-20

### Added

- allowlist parser-only `RPG_POS_BEEPER_PRINTER` per limitare il buzzer a POS
  specifici (per esempio `2,3`), watcher read-only dello spool in crescita a
  100 ms con deduplica del fallback DB e monitor ICMP asincrono dei target
  fisici ogni 10 secondi per gli stati dashboard;
- colonna Web “Ora cassa” distinta dall’ora di acquisizione, con precisione e
  provenienza osservate; intestazioni della tabella Documenti riordinabili via
  trascinamento o tastiera e ordine persistito nel browser;
- notifica opzionale con buzzer POS80 non appena la preclassificazione bounded e
  senza OCR riconosce una nuova `COMANDA` POS completa, prima di OCR e commit:
  polling ingestion/parser a 250 ms, budget osservabile di 2 secondi e code
  separate per device, mai su RCH o durante reparse storici;
- correlazione `rpg-correlation-1.4.0` della sequenza di vendita composta da
  comanda, baseline gestionale/preconto, Documento Commerciale e copia
  gestionale, con vincoli congiunti su tavolo, articolo, direzione temporale e
  finestre bounded anti-bridge;
- campi versionati distinti per progressivo proprio osservato, suffisso RCH e
  riferimento commerciale, con ricerca, tabelle Web, JSON e PDF; l'eventuale
  codice commerciale completo risolto dalla correlazione resta una proiezione
  read-only con provenienza esplicita;
- dashboard con elenco rosso degli episodi economici nel periodo selezionato,
  totale dell'ammanco potenziale e collegamenti alla transazione e ai documenti.

### Changed

- parser ESC/POS `1.3.0`: normalizzazione dichiarata della sola `O` scambiata
  dall’OCR per zero nel prefisso numerico del tavolo (`O1-R` → `01-R`), con
  valore OCR originale conservato; parser RCH `1.3.0`: data/ora estratta solo
  quando visibile nel testo stampato catturato;
- la WebUI presenta `KITCHEN_ORDER` come “COMANDA” e i device `pos_1`, `pos_2`
  e `pos_3` come BAR, CUCINA e PIZZERIA, mantenendo invariati gli identificatori
  persistiti e i contratti API;
- motore antifrode `rpg-fraud-1.2.0`: una riduzione materiale tra baseline e
  chiusura genera un solo `MODIFICA_POST_PRECONTO`, includendo importi,
  percentuale, differenze di riga e riferimenti documentali append-only;
- risposte dispositivo, copie di output, footer tecnici a zero e sintomi
  economici già assorbiti dall'alert primario non generano più alert operativi
  duplicati; gli alert storici riconoscibili vengono riclassificati senza
  cancellarne evidenza o storia;
- il parser RCH conserva soltanto il suffisso realmente osservato nelle
  risposte di stato e non costruisce un falso codice completo dai digit di
  stato; i progressivi generati internamente dalla RCH sono dichiarati non
  osservabili nel flusso quando manca una fonte indipendente.

## [0.4.2] — 2026-08-16

### Fixed

- normalizzati a `0755` per le directory e `0644` per i file i contenuti
  statici frontend, inclusi quelli già presenti con lo stesso hash, impedendo
  il `403 Forbidden` nginx causato dalla build con `umask 027`;
- aggiunta una postcondizione HTTP sulla root WebUI: l'updater non dichiara più
  successo se API e servizi sono sani ma `index.html` non è servibile.

## [0.4.1] — 2026-08-16

### Added

- quattro temi web persistenti e accessibili (`Office`, `Scuro`, `Unix old
  school`, `Hacker`), selezionabili dall'angolo superiore destro anche prima
  del login;
- updater da tag Git annotato `update_control_plane_from_git.sh`, con build
  frontend pulita, verifica identità versione e invarianti PID, invocation ID,
  timestamp di avvio e listener dei due proxy.

### Changed

- la modalità `--control-plane-only` mantiene un unico lock tra backup e
  installazione, non esegue mutazioni APT e non riavvia MariaDB; nuove
  dipendenze o configurazioni DB richiedono una finestra di manutenzione;
- drawer, AppBar, login, dashboard, tabelle, stati e anteprima scontrino usano
  token cromatici coerenti e leggibili in tutti i temi.

## [0.4.0] — 2026-08-15

### Added

- correlazione degli episodi di vendita `rpg-correlation-1.3.0`, con confini
  dopo la chiusura economica, conflitti espliciti di identità, diametro bounded
  dei dispatch POS e componenti ausiliari non colleganti;
- attribuzioni append-only dei prezzi mancanti sulle comande POS, con fonte a
  riga/versione completa, algoritmo, confidenza e conflitti visibili senza
  selezione arbitraria;
- filtri temporali timezone-aware e half-open su dashboard, transazioni,
  documenti, ricerca, job, alert ed export; dashboard web sugli ultimi sette
  giorni per default;
- pagina di revisione dei job tecnicamente incompleti, download RAW autorizzato
  e azioni `VERIFY_USABLE`, `EXCLUDE_FROM_ANALYSIS` e `REOPEN_REVIEW`;
- metriche dashboard distinte per alert operativi, episodi con riduzione,
  differenza economica non duplicata, incompleti pendenti e alert archiviati;
- provisioning interattivo `retailprintguard-configure-review`, che conserva
  soltanto un hash Argon2id in un file ambiente protetto.

### Changed

- un'unica anomalia economica `MODIFICA_POST_PRECONTO` raccoglie importi e diff
  di righe senza moltiplicare alert o perdita stimata; conti divisi completi,
  rimborsi separati, addebiti camera e delta di comanda sono trattati secondo la
  loro semantica osservata;
- alert legacy riconducibili a difetti noti vengono riclassificati in modo
  append-only e hash-chained; gli alert superseded o non operativi restano
  nell'archivio ma non alterano lo stato corrente della transazione;
- il PDF delle comande usa un layout termico compatto con tavolo, coperti,
  portate, quantità leggibili, prezzi osservati/derivati e provenienza, evitando
  la duplicazione del testo normalizzato;
- `update.sh --control-plane-only` rifiuta release con artefatti data plane
  o closure runtime differenti prima di qualsiasi DDL, riavvia soltanto
  worker/API, ricarica nginx e verifica che i PID dei due proxy siano rimasti
  invariati;
- alert operativi come vista web predefinita, archivio esplicito e drill-down
  economico limitato a episodi chiusi con riduzione attiva.

### Security

- la revisione ad alto impatto degli incompleti richiede ruolo `ADMIN`, nuova
  autenticazione con segreto dedicato e motivazione; l'esclusione riguarda solo
  l'analisi e non elimina RAW, manifest, documenti o audit; una revisione
  riaperta resta esclusa fino a `VERIFY_USABLE`;
- il segreto di conferma non è ammesso in chiaro in YAML, repository, argomenti
  della shell o log.

## [0.3.1] — 2026-08-14

### Fixed

- corretti i parametri delle rotte frontend per i dettagli di documenti e
  transazioni: la pagina ora interroga realmente l'API usando l'UUID indicato
  nell'URL;
- la diagnostica usa le metriche spool persistite dall'ingestion worker e non
  sovrascrive più lo stato reale con `unknown`;
- API, dashboard, ricerca e transazioni selezionano la versione parser attiva,
  mantenendo coerenti reparse, attivazione e rollback;
- la vista scontrino e il PDF usano una proiezione leggibile che nasconde le
  annotazioni tecniche ESC/POS senza modificare testo normalizzato o RAW;
- le risposte tecniche RCH sono separate dalla vista documentale primaria, ma
  restano consultabili come evidenze; stampe distinte in job differenti non
  vengono eliminate o fuse;
- errori e retry del parser concorrono allo stato diagnostico e i contatori
  dashboard derivano dai documenti della versione parser selezionata.

## [0.3.0] — 2026-08-14

### Added

- parser ESC/POS `1.2.0` con ricostruzione bounded delle bande raster `ESC *` e
  OCR Tesseract confinato al worker parser, per estrarre il tavolo senza
  coinvolgere il relay o modificare il RAW;
- semantica POS versionata per portata, quantità firmate, descrizioni mandate
  a capo, timestamp documento e campi identificativi; una variazione `-1x`
  resta un delta e diventa rimozione solo quando lo stato derivato arriva a
  zero;
- correlazione `rpg-correlation-1.2.0` per dispatch simultanei su reparti POS
  differenti e per variazioni recenti sullo stesso tavolo/dispositivo, con
  overlap articolo obbligatorio e criteri leggibili;
- migrazione append-only dei campi semantici in `document_versions` e della
  portata in `document_lines`, con selezione della versione parser attiva.

### Changed

- l'identità immutabile della build ESC/POS include anche versione e lingua
  del runtime OCR disponibile; il reparse crea una nuova versione senza
  sovrascrivere RAW o interpretazioni precedenti;
- l'installer Debian aggiunge i pacchetti Tesseract italiano e inglese soltanto
  al control plane parser. I servizi proxy restano privi di OCR e database.

## [0.2.1] — 2026-08-14

### Fixed

- il backup pianificato conserva contenuti e timestamp senza replicare UID/GID
  nello staging root-only e normalizza i mode delle evidenze a `0750/0640`;
  resta quindi compatibile con l'unità systemd priva di `CAP_CHOWN` e con
  `RestrictSUIDSGID=yes`, mentre il restore applica esplicitamente le identità
  locali verificate;
- aggiunta una regressione sul contratto tra hardening dell'unità backup e
  opzioni `rsync`.

## [0.2.0] — 2026-08-14

### Added

- renderer PDF receipt-style deterministico, versionato e bounded, endpoint
  autenticato con checksum e download integrato nella web application;
- metadati dispositivo validati (`mac_address`, reparto e ruolo) con migrazione
  MariaDB e valori di esempio esclusivamente sintetici;
- regola composita `MODIFICA_POST_PRECONTO` con chiusure economiche distinte da
  chiusure fiscali e diff spiegabile;
- pacchetto documentale di incident assessment, matrice delle evidenze, analisi
  della causa, data flow as-is/to-be, ADR del trasporto e piani verificabili di
  test, deployment e rollback;
- strumenti operativi sicuri per test, validazione offline delle catture,
  reprocessing controllato, verifica segreti ed export auditato dei documenti;
- `AGENTS.md` con vincoli espliciti per data plane, apparati, privacy ed
  evidenze.

### Documentation

- registrata la distinzione tra osservazioni fotografiche, RAW/timeline,
  database e log, senza pubblicare IP, MAC, PII, UUID o hash operativi;
- documentata la mitigazione dell'incidente: arresto del solo worker antifrode,
  con proxy POS/RCH lasciati attivi e senza probe o restart degli apparati.

### Fixed

- reverse tail ora basata su inattività, abort sincrono del trasporto prima del
  rilascio lock, ordine timeline completion-safe, capture non bloccante e
  recovery `PARTIAL` coerente;
- parser ESC/POS/RCH corretti per cut legacy, quantità/prezzo, totale copia/IVA,
  status d'errore, annulli e documenti camera/non riscossi;
- fingerprint antifrode reso stabile tra polling e batch ingestion
  solo-duplicati non più persistiti;
- duplicati alert storici preservati ma marcati con relazione canonica tramite
  migrazione non distruttiva;
- API e frontend corretti per paginazione, query N+1, mapping, logout/cache,
  ricerca, export sicuro, error state e download evidenze.

### Security

- download RAW/TXT/JSON/PDF verificati con SHA-256 e auditati;
- nginx corredato da esempio TLS e security gate per segreti/artefatti privati.

## [0.1.9] — 2026-08-13

### Changed

- nginx espone esplicitamente la webapp su `0.0.0.0:8081`, mantenendo FastAPI
  su loopback; documentati firewall e HTTPS richiesti;
- aggiunti comandi operativi protetti per start, stop, restart e log unificati,
  oltre all'inventario delle directory dati e al troubleshooting rapido.

## [0.1.8] — 2026-08-13

### Fixed

- `status.sh` e `healthcheck.sh` producono nuovamente output su Debian: il
  comando `df` non combina più le opzioni GNU incompatibili `-P` e `--output`.

## [0.1.7] — 2026-08-13

### Fixed

- la release e la virtualenv sono ora leggibili e attraversabili, ma non
  scrivibili, dagli account systemd isolati; l'installer verifica realmente
  l'import del package come utenti POS e RCH prima di pubblicare la release.

## [0.1.6] — 2026-08-13

### Fixed

- la virtualenv Debian viene ora costruita direttamente nel percorso definitivo
  della release content-addressed: gli shebang di Alembic e degli entrypoint
  systemd non fanno più riferimento alla directory temporanea `.stage.*`;
- installer e restore invocano Alembic tramite il Python della release e
  l'installer verifica preventivamente tutti gli entrypoint di servizio.

## [0.1.5] — 2026-08-13

### Fixed

- il contratto tra validatore, installer e restore usa ora un separatore TAB
  esplicito per tipo e ID dispositivo, evitando che l'`IFS` shell sicuro
  interpreti valori come `pos pos_1` come un unico tipo non supportato.

## [0.1.4] — 2026-08-13

### Fixed

- l'installer Debian installa da un lock SHA-256 separato `setuptools`,
  `wheel` e `packaging` prima del package con `--no-build-isolation`, evitando
  l'incompatibilità del `setuptools` incluso nella venv Debian 12.

## [0.1.3] — 2026-08-13

### Fixed

- pnpm è fissato alla versione usata dal progetto e `esbuild` è l'unica
  dipendenza frontend autorizzata a eseguire il proprio script di build.

## [0.1.2] — 2026-08-13

### Fixed

- il cutover richiede ed esegue un helper di rete root-owned specifico del
  sito dopo la rimozione dei VIP legacy e prima del postcheck dei listener.

## [0.1.1] — 2026-08-13

### Fixed

- il cleanup legacy distingue i runtime installati dalle configurazioni ed
  evidenze preservate, rendendo una seconda esecuzione un no-op sicuro.

## [0.1.0] — 2026-08-13

### Added

- `cleanup_legacy.sh`: inventario dry-run, quiescenza TCP, backup verificato,
  handover esplicito di IP/firewall e rimozione non distruttiva dei runtime
  standalone tramite i rispettivi uninstaller congelati;
- runbook completo di migrazione da `printproxy` e `commercialRCHproxy`;
- monorepo RetailPrintGuard con configurazione YAML strict per tre POS e una
  RCH;
- relay TCP full-duplex protocol-neutral con ACL, timeout, backpressure, lock
  per target e failure policy esplicita;
- spool bidirezionale append-only con RAW separati, timeline hash-chained,
  manifest, `.ready` e recovery di job incompleti;
- adapter read-only per spool canonico, `commercialrchproxy.capture.v1`,
  `commercialrchproxy.pharsed.v1` e printproxy v3;
- parser nativi puri e bounded per ESC/POS e frame RCH osservati, con span raw,
  confidenza, warning e risposte device separate;
- worker parser DB separato con verifica RAW, SHA-256 della build, identità
  documento stabile, versionamento append-only, response RAW, retry/backoff e
  reparse one-shot;
- ingestion/import storico con DTO normalizzati, retry/backoff, quarantena e
  contratto transazionale idempotente;
- schema SQLAlchemy/Alembic MariaDB per evidenze, documenti versionati, ordini,
  correlazioni, antifrode, utenti, audit e import;
- repository SQLAlchemy per API e ingestion;
- correlation engine `rpg-correlation-1.0.0`, diff righe e gestione conti
  separati, incluso il legame bounded delle risposte RCH al job/sessione;
- sedici regole antifrode deterministiche con whitelist e fingerprint;
- worker DB e CLI one-shot/continui per correlazione e antifrode, con
  persistenza idempotente di correlazioni, ordini, eventi, snapshot, alert,
  evidenze e storia;
- selezione transazionale della build parser attiva con motivo, rewind
  controllato del watermark, evento tecnico e audit hash-chained;
- API FastAPI `/api/v1`, Argon2/JWT/RBAC, audit e header di sicurezza;
- CLI locale per bootstrap unico del primo `ADMIN`, password solo da doppio
  prompt, policy forte, Argon2id, ruoli iniziali e audit hash-chained;
- frontend React/TypeScript/MUI in italiano;
- asset Debian per installazione, systemd, nginx, MariaDB, logrotate, backup,
  restore, update, rollback, diagnosi e uninstall non distruttivo;
- lifecycle Alembic corretto per il commit esplicito del revision marker su
  MariaDB e downgrade in ordine inverso delle dipendenze foreign key;
- suite sintetica Python e documentazione operativa/architetturale.

### Security

- segreti esclusi dal YAML e dagli ambienti proxy;
- validazione path/symlink/size/schema/hash/HMAC sugli archivi;
- MariaDB, API e nginx limitati a loopback per default;
- servizi separati con identità minime e hardening systemd.
- account Linux distinti per proxy POS e RCH e spool canonico read-only per
  ingestion;

### Known limitations

- copertura dei dialetti reali, filtri fini del reparse storico e
  orchestrazione avanzata dei ricalcoli non ancora complete;
- collaudi hardware, PCAP, runtime DB/restore e Debian 12 target non attestati;
- vedere [docs/LIMITI_NOTI.md](docs/LIMITI_NOTI.md).
