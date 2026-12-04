# Pontis v1.0.0 — Release Notes & Announcement Drafts

---

## 1. GitHub Release Notes (`v1.0.0`)

**Pontis v1.0.0** is the first stable Linux release of Pontis — a desktop application (Python/PySide6) for safe bidirectional folder synchronization powered by **rclone** (`>= 1.66.0`).

### Highlights
- **Bidirectional (`rclone bisync`) & One-Way (`rclone sync`) Profiles:** Step-by-step wizard with local and cloud folder browsing, plus `--include`/`--exclude` filters, `--bwlimit`, `--transfers`, `--check-access`, and live command preview.
- **Built-in Safety Guardrails:** Mandatory `--dry-run` simulation before the first sync of any profile, friendly mass-deletion confirmation above threshold (default: 25 files), isolated per-profile `--workdir` and `flock` locking, `--drive-skip-gdocs` enabled by default, and no automatic `--resync` after errors.
- **Interactive Conflict Resolution & History:** Side-by-side resolution for `*.conflict1` / `*.conflict2` files (local and cloud) and rotating execution logs with export.
- **Unified Automation & System Tray:** Choose per profile between **Manual**, **Automatic (real-time + periodic cloud checks)**, or **Scheduled times only** (intervals, daily, weekly), with background tray operation (`QSystemTrayIcon`), smart close-to-tray behavior, virgin-profile automation safety lock, and post-download sync suppression.
- **Credentials, Security & Portability:** Isolated `~/.config/pontis/rclone.conf` (`0600`), optional OS keyring password protection, strict extra-flag validation, conflict path-traversal guards, HTTPS-verified update links, credential-free JSON profile import/export, existing `rclone` shell script importer, zero telemetry, and no ads.
- **Bilingual UI & Delta Packaging:** Follows your system locale with English fallback (switchable live between `en` and `pt_BR`), Light/Dark/System themes, keyboard navigation, and Linux `x86_64` AppImage with `.zsync` delta updates (Gear Lever / AppImageUpdate).

### Download & Verify (Linux x86_64 AppImage)

Requires `rclone >= 1.66.0` installed on your system:

```bash
sha256sum -c Pontis-1.0.0-x86_64.AppImage.sha256
chmod +x Pontis-1.0.0-x86_64.AppImage
./Pontis-1.0.0-x86_64.AppImage
```

---

## 2. Community Post — English (`r/linux`, `r/opensource`, `r/rclone`, `r/selfhosted`)

**Title:** `Pontis v1.0.0 — A free, open-source Linux GUI for safe two-way cloud sync powered by rclone`

Hi everyone,

I built **Pontis** (GPL-3.0-or-later, Python + PySide6) to solve a problem I ran into on Linux: I wanted a clean desktop UI around `rclone bisync` (Google Drive, OneDrive, Dropbox, S3, SFTP, WebDAV, etc.) with guardrails so I wouldn't accidentally wipe files or forget `--dry-run` / `--resync` rules.

I've been using it daily myself, and today I'm tagging **v1.0.0** for Linux (`x86_64` AppImage + source install).

**What it does:**
- **Mandatory first `--dry-run`** on every new profile, showing planned copies and deletions before touching real files.
- **Mass-deletion protection** (default threshold: 25 files) with an explicit review dialog if exceeded, and **never** auto-running `--resync` after a failure.
- **Conflict resolution UI** for `*.conflict1` / `*.conflict2` files (both local and remote).
- **Isolated credentials:** keeps its own `~/.config/pontis/rclone.conf` (`0600`) without touching `~/.config/rclone/rclone.conf`, with optional OS keyring encryption support.
- **Unified Automation & System Tray:** run profiles manually, automatically (real-time local watch + periodic cloud checks), or on intervals/daily/weekly schedules in the background while minimized to the system tray.
- **Safety-first guardrails:** mandatory first `--dry-run`, mass-deletion confirmation, conflict path-traversal protection, strict flag validation, and **no** automatic `--resync` after failures.
- **Script importer & CLI:** import existing `rclone` shell scripts, export/import profiles as credential-free JSON, or run headlessly via `pontis run <profile>`.
- **Linux AppImage + `.zsync`:** single-file `x86_64` AppImage with embedded delta-update metadata (compatible with Gear Lever and AppImageUpdate), zero telemetry, no ads, 100% open source.

*(Note: v1.0.0 runs natively on Linux with in-app background/tray automation; native OS background timers like `systemd --user` and Windows/macOS support are planned for future versions.)*

- Repository & Docs: <https://github.com/lcazevedo/pontis>
- Download (`v1.0.0` AppImage): <https://github.com/lcazevedo/pontis/releases/tag/v1.0.0>

Feedback, bug reports, and PRs are very welcome!

---

## 3. Community Post — Português (Brasil) (Diolinux Plus, TabNews, `r/brdev`)

**Título:** `Pontis v1.0.0 — Interface gráfica livre para sincronização bidirecional com nuvem no Linux (usando rclone)`

Olá, pessoal!

Acabei de lançar a versão **1.0.0** do **Pontis** — um aplicativo desktop para Linux em Python/PySide6 (licença **GPL-3.0-or-later**) que cria uma camada visual amigável e segura em volta do `rclone bisync` (Google Drive, OneDrive, Dropbox, S3, SFTP, etc.).

O **Pontis** é um aplicativo desktop para Linux em Python/PySide6 (licença **GPL-3.0-or-later**) que cria uma camada visual amigável e segura em volta do `rclone bisync` (Google Drive, OneDrive, Dropbox, S3, SFTP, WebDAV, etc.).

Ele foi criado para quem precisa de sincronização bidirecional confiável no Linux com assistente visual, automação flexível em segundo plano, filtros fáceis, histórico de logs e proteções contra exclusões acidentais ou erros com `--resync`.

**Principais recursos da v1.0.0:**
- **Simulação obrigatória (`--dry-run`)** antes da primeira sincronização real de cada perfil.
- **Automação Unificada e Bandeja do Sistema:** escolha por perfil entre **Manual**, **Automática (tempo real + verificação periódica na nuvem)** ou **Apenas agendada** (intervalos, diário ou semanal), com execução contínua na bandeja do sistema (*System Tray*).
- **Proteção contra exclusões em massa** (limite padrão configurável de 25 arquivos, com revisão explícita antes de apagar) e **nunca** repete `--resync` automaticamente após erro.
- **Resolução interativa de conflitos** (`*.conflict1` / `*.conflict2`) tanto locais quanto na nuvem.
- **Credenciais isoladas:** usa `~/.config/pontis/rclone.conf` (`0600`) sem mexer no seu `~/.config/rclone/rclone.conf`, com senha opcional no *keyring* do sistema.
- **Importador de scripts `rclone` e CLI:** importe scripts shell existentes, exporte/importe perfis em JSON (sem segredos) e execute via CLI (`pontis run <perfil>`).
- **Bilíngue (`pt_BR` e `en`), temas Claro/Escuro, zero telemetria e AppImage com `.zsync`:** compatível com atualizações incrementais no Gear Lever / AppImageUpdate.

*(Obs.: a v1.0.0 oferece automação em segundo plano enquanto o app estiver rodando na bandeja no Linux; integração com timers nativos como `systemd --user` e suporte a Windows/macOS ficam para versões futuras.)*

- Repositório e guias em PT-BR: <https://github.com/lcazevedo/pontis/blob/main/README.pt-BR.md>
- Download (`v1.0.0` AppImage): <https://github.com/lcazevedo/pontis/releases/tag/v1.0.0>

Feedbacks, sugestões e contribuições são super bem-vindos!
