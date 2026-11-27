# Masar · مسار — rules for Claude sessions

Masar is a private Parkinson's motor diary (Hauser states, 30-minute slots) that patients install
from https://ekhlasassaedi-maker.github.io/masar/ as a Home Screen web app (PWA). The clinic side is
the Movement Dashboard (private repo `ekhlasassaedi-maker/movement-tools`). Owner: Dr. Ekhlas
(time zone Asia/Riyadh). She is a clinician, not a developer: explain changes in plain words.

## How work flows
- **The repo is the source.** Edit `app.js`, `styles.css`, `sw.js` and the other files directly.
  The old prototype artifact and build script (xform102) are history, not the source.
- **Never push to `main`.** `main` is what GitHub Pages serves to patients' phones. Work on a branch
  and open a pull request. Ekhlas merges; merging is the release.
- **One small change per pull request**, explained in plain language: what changes for the patient,
  what changes for the clinic, how it was tested, anything she must do after merging.
- **Tests before every pull request:** run the browser tests in `tests/` (Playwright). A change that
  touches storage, sharing formats or updates must include the upgrade test from the live version
  (install the current `main`, record a diary, switch to the branch, confirm nothing is lost).
- **Versions:** a release that changes app files bumps `APP_VERSION` in `app.js` and `VERSION` in
  `sw.js` together (e.g. `1.0.3` / `masar-1.0.3`), otherwise phones never get the update.
- **Status doc:** at the end of a session that changed something, update the status doc
  "Status update — Movement Dashboard and Masar" (https://claude.ai/artifact/C6LENzRSxUPbuwbWhhNaVJ)
  with the Claude Docs connector, following "Working rules - read first" in the claude.ai project
  "Movement Disorders Scales". Edit only what changed; add a row to the Update log.

## Reminder server (`server/worker.js`)
- Cloudflare Worker `masar-push` with D1 database `masarpush`, at
  https://masar-push.ekhlas-assaedi.workers.dev. Opening that address shows its version.
- `server/worker.js` is the reference copy. Deploying it is a manual step in Cloudflare that
  Ekhlas does herself, unless she approves an automated deploy.
- **Secrets:** never write, print or commit the VAPID private key or any other secret. She enters
  them in Cloudflare herself.

## Standing decisions (do not change without her say)
- **Privacy:** the name and the clinic's patient ID never leave the phone. Only a random 10-digit
  diary ID is shared. The reminder server receives only an anonymous install ID, the push address and
  reminder times.
- **Language:** Arabic is the default, English second. Western digits (1, 2, 3) in both.
- **Design:** "Midnight" dark look, her own logo. State colours: OFF red, ON green, ON with
  non-troublesome dyskinesia yellow, troublesome dyskinesia orange, asleep slate #6F86B0.
- **Diary days:** the 3 days before the clinic visit; patients may record any day.
- **Phone alerts (since 1.0.2):** only the appointment reminder, 9:00 AM on each of the 3 diary days.
  No dose alarms, no "how do you feel" alarms. Doses are shown inside the app.
- **Good ON** = ON without dyskinesia + ON with non-troublesome dyskinesia (same in the dashboard).
- **Shared formats:** the clinic file (`movement-diary` v1) and the QR format in `lib/masar-link.js`
  are read by the dashboard. Change them only together with the dashboard, and keep old files readable.
- **Same web address for good:** each address has its own storage on the phone.

## Backlog
Small tasks live in GitHub Issues. Background and history: the claude.ai project docs
"Masar - start here", "Masar future edits" and "Masar 1.0.2 - reminders rewrite and code review".
