# GoProfit internal endpoints

Reverse engineered from the web app. Not official. Can change without notice.

- App: `https://goprofit.cloud` (nginx, PHP, framework "21BS4", folder `/panelbs4dev/`).
- Public website: `https://sito.goprofit.cloud` (WordPress). `/` of the app goes there when
  there is no session.
- Session: cookie `PHPSESSID`.
- `/api/` exists and returns 403 without credentials.

## Login

### `GET /login`

HTML page with five forms (`form_login`, `form_2factor`, `form_updatepass`,
`form_recoveruser`, `form_recoverpass`). Script: `/panelbs4dev/js/login3.js`.

### `POST /panelbs4dev/lib/login3.php`

Body: `multipart/form-data`. Reply: JSON.

| `Azione` | Fields |
| --- | --- |
| `login` | `redirjs=1`, `page_redir=%2Flogin`, `CodiceDevice`, `username`, `password` |
| `login_2factor` | `page_redir`, `CodiceDevice`, `2factcode` |
| `passwordscaduta` | `username`, `password`, `passwordnew`, `passwordnewconfirm` |
| `recuperodaemail` | `email` |
| `recuperodausername` | `username` |

Reply fields:

| Field | Meaning |
| --- | --- |
| `success` | `true` or `false`. |
| `dest_url` | URL-encoded page to open. Present means logged in. |
| `div_mostrare`, `div_nascondere` | Element ids to show or hide. `div_login_codice` = 2FA step. `div_updatepass` = password expired. |
| `parametri_settare` | Element id to value. Ids, not field names (for example `CodiceDevice_2factor`). |
| `messaggio_errore`, `DivMostrare` | Error text (can contain HTML) and the alert element id. |
| `return_string`, `return_content` | Older format for errors and messages. |
| `messaggio_successo` | Message after a recovery email. |

Not confirmed yet:
- What `CodiceDevice` is. It is empty on the login page. It is probably a trusted-device
  token after the 2FA step.
- How long a session stays valid.

## App pages

To do: run `goprofit-mcp discover` and add the results here.
