# Frontend Docker esterno per il core Debian

Il browser si collega in HTTPS all’host Docker. Il container serve le pagine React e inoltra `/api/v1/` al server Debian su cui gira RetailPrintGuard. Quel server esegue core, acquisizione dalle stampanti, parser, database ed esportazioni. Anche il login del frontend esterno usa gli utenti e i ruoli esistenti. Questo deployment si esegue sul solo host web.

## Beeper delle stampanti Comande

Il frontend esterno e la versione all-in-one usano gli stessi profili. Per
configurare e provare i segnali da **Dispositivi** serve un account ADMIN e il
core dalla versione 0.5.15 con la migrazione applicata e il parser attivo.
Il container web comunica con l'API del core. Il parser in sede invia il
segnale alla stampante configurata. Dalla versione 0.5.16 il parser aspetta
la chiusura della sessione per le Comande del reparto CUCINA. La prova manuale
resta immediata. La dashboard richiede il core 0.5.16 per confrontare gli
importi degli scontrini e delle fatture con le chiusure RCH ed Epson.
Per ricerca associata, quote di pagamento e addebiti per camera usare il
frontend e il core 0.5.17 o successivi.

## Configurazione

Copiare [site.conf.example](site.conf.example) come `/etc/retailprintguard/site.conf` sull’host Docker. Il file contiene coppie `NOME=valore`.

| Impostazione | Valore da scegliere |
| --- | --- |
| `WEB_BIND_IP` | IP assegnato **all’host Docker**. `127.0.0.1` per la prova locale, IP privato o VPN per i revisori remoti, oppure IP dell’interfaccia raggiunta dall’ingresso pubblico. |
| `WEB_PORT` | Porta HTTPS vista dal revisore. Il valore iniziale è `8443`. |
| `CORE_API_ORIGIN` | Origine del **server Debian** raggiungibile dal container, ad esempio `https://core.example.invalid`. Specificare solo schema, host ed eventuale porta. |
| `CORE_API_ALLOW_HTTP` | Impostare `true` per usare l’ingresso HTTP esistente di Debian attraverso una LAN fidata o una VPN, ad esempio `http://192.0.2.10:8081` (IP dimostrativo). Per un collegamento su Internet usare HTTPS verificato o VPN. |
| `WEB_TLS_DIR` | Directory assoluta sull’host web con `fullchain.pem` e `privkey.pem`. Il certificato deve coprire il nome usato nel browser. Su Linux il gruppo 101 del container deve poter attraversare la directory e leggere la chiave (ad esempio directory 0750 e chiave 0640). |
| `CORE_API_TLS_NAME` | Facoltativo. Nome DNS del certificato del core quando `CORE_API_ORIGIN` usa un IP. Per una CA privata aggiungere `core-ca.pem` a `WEB_TLS_DIR`. |
| `WEB_IMAGE` | Immagine locale o del proprio registry. Il tag di sviluppo è `retailprintguard/web:local`. |

## Avvio

Dalla radice della copia del repository o del kit, verificare il file e avviare il servizio. Con i sorgenti disponibili:

```bash
docker compose --env-file /etc/retailprintguard/site.conf -f deploy/split/compose.web.yaml config --quiet
docker compose --env-file /etc/retailprintguard/site.conf -f deploy/split/compose.web.yaml up -d --build
```

Con l’archivio immagine Linux amd64 già costruito:

```bash
docker load -i retailprintguard-web-linux-amd64.tar
docker compose --env-file /etc/retailprintguard/site.conf -f deploy/split/compose.web.yaml up -d --no-build
```

Aprire `https://<nome-del-frontend>:<WEB_PORT>/`. Per l’accesso da fuori sede, il client deve poter raggiungere l’host web via VPN oppure tramite un ingresso HTTPS autorizzato (DNS, indirizzo pubblico e regola perimetrale della sede). Il container deve poter raggiungere l’API del core attraverso il percorso indicato. Se il frontend si trova in cloud, configurare questo collegamento privato anche dal cloud alla sede.

Per verificare separatamente servizio web e collegamento al database, usare i comandi seguenti; sostituire dominio e porta con quelli del sito.

```bash
docker compose --env-file /etc/retailprintguard/site.conf -f deploy/split/compose.web.yaml ps
curl --fail https://web.example.invalid:8443/api/v1/system/health
```

## Modifiche e ripristino

Per cambiare IP, porta, core o certificati, salvare il precedente `site.conf` e ricreare il container:

```bash
docker compose --env-file /etc/retailprintguard/site.conf -f deploy/split/compose.web.yaml up -d --no-build --force-recreate
```

Prima di sostituire un’immagine, assegnare un tag di ripristino a quella effettivamente in esecuzione:

```bash
web_id=$(docker compose --env-file /etc/retailprintguard/site.conf -f deploy/split/compose.web.yaml ps -q web)
docker tag "$(docker inspect --format '{{.Image}}' "$web_id")" retailprintguard/web:previous
```

Per tornare indietro, ripristinare il file e i certificati precedenti, impostare `WEB_IMAGE=retailprintguard/web:previous` e ripetere il comando di ricreazione. Per spegnere soltanto il frontend esterno, eseguire `docker compose --env-file /etc/retailprintguard/site.conf -f deploy/split/compose.web.yaml down`.
