# Environment Variables (`ENV.template.md`)

Never commit `.env` files or real credentials to Git.

## Core & Dashboard
| Variable | Default | Description |
|---|---|---|
| `ENABLE_LIVE_TRADING` | `"false"` | **Safety Lock.** Must be `"true"` to allow `AngelOneBroker.place_order()` or `paper: false` configs. |
| `PORT` | `"8765"` | Local port for `web.dashboard`. |

## Kronos AI Cone (Optional)
| Variable | Default | Description |
|---|---|---|
| `KRONOS_TOKENIZER` | `"NeoQuasar/Kronos-Tokenizer-base"` | Hugging Face tokenizer ID used by `adapters/kronos_worker.py`. |
| `KRONOS_MODEL` | `"NeoQuasar/Kronos-small"` | Hugging Face model ID used by `adapters/kronos_worker.py`. |

## Phase 3 — Angel One SmartAPI (Not Required for Paper Mode)
| Variable | Default | Description |
|---|---|---|
| `ANGEL_API_KEY` | *(unset)* | SmartAPI app private key (`X-PrivateKey` header). |
| `ANGEL_CLIENT_CODE` | *(unset)* | Angel One client ID. |
| `ANGEL_PASSWORD` | *(unset)* | Angel One trading PIN/password. |
| `ANGEL_TOTP_SECRET` | *(unset)* | Base32 TOTP secret for RFC 6238 2FA token generation. |
