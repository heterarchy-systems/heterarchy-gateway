# Module settings

Each `{module}_settings.env` file belongs to its corresponding module under `app/shared/settings_modules/`:

| File | Configuration |
| --- | --- |
| `gateway_settings.env` | Gateway runtime resource/simulation policy (`GatewayRuntimeSettings`) and standalone server bind host/port (`GatewayServerSettings`) |
| `forge_settings.env` | Upstream Forge backend base URL (`ForgeSettings`) |
| `orchestration_settings.env` | Upstream Orchestration backend base URL (`OrchestrationSettings`) |
| `database_settings.env` | Gateway PostgreSQL async database URL and pool settings (`DatabaseSettings`) |

Copy each `*_settings.env.example` to the same filename without `.example`, then edit deployment values.
Actual `*_settings.env` files are private and excluded from Git; never commit secrets.
No field has an automatic default. Missing keys fail validation; nullable values (where allowed) must be explicitly written as `null`.

Each config model reads only its own `{module}_settings.env` file: checkout-local `module_setting_envs/` candidates are followed by `../module_setting_envs/` and `./module_setting_envs/`. Process environment variables always take precedence over env files. Configure the host Gateway's database URL with the loopback port exposed by Compose. Root `.env` is separate from the Gateway module settings.
