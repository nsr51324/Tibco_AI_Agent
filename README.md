# TIBCO AI Log Assistant (Read-Only)

This is an AI assistant for analyzing **TIBCO BW5 / EMS / Hawk / Linux** logs in a **fully read-only mode**. It uses **Python**, **Streamlit**, and the **Google Gemini API** (through Function Calling) to run specific search tools (`get_last_logs`, `search_logs`, `get_logs_by_date`, `get_incident_window`, and `search_runbooks`) against local log files and documents in `data/runbooks/`. It cannot modify files or execute commands on servers.

The system is designed to be **company-agnostic** through one shared configuration file ([config/config.yaml](config/config.yaml)) and one prompt template ([config/prompt_template.yaml](config/prompt_template.yaml)). It automatically redacts sensitive data, includes two security guards:

- A **destructive-command guard** that rejects actions such as `restart`, `delete`, and `purge`.
- A **customer-data and secrets guard** that rejects requests for phone numbers, MSISDN values, passwords, API keys, and customer data in both Arabic and English.

The system produces structured comparison tables through JSON Schema to avoid table truncation and provides a **demo fallback** that returns real log records through Python tools when Gemini is unavailable, such as after `429` or `504` responses.

---

## Project Structure

```text
tibco_ai_agent_mvp/
├── streamlit_app.py       # Main web interface (Chat + Live Logs + Settings)
├── run_ui.ps1             # Streamlit launcher for Windows (127.0.0.1:8505)
├── run_ui.sh              # Streamlit launcher for Linux (127.0.0.1:8505)
├── requirements.txt       # Required Python dependencies with pinned versions
├── .env.example           # Environment-variable template (no real secrets)
├── .gitignore             # Excludes .env, .venv/, logs/, __pycache__/, and data/sources.json
├── agent/                 # Agent logic: Gemini loop, allowed tools, prompts, and audit
├── app/                   # System health-check utility (python -m app.doctor)
├── config/                # config.yaml and .env loading plus prompt_template.yaml
├── data/                  # sample_logs/ (read-only), runbooks/, and generated sources.json
├── docs/                  # Technical documentation and delivery reports (DOCUMENTATION.md)
├── examples/              # Configuration and log templates for a new company (company_b; see examples/README.md)
├── integrations/          # Log-source management and passive EMS TCP/TLS connectivity checks
├── knowledge_base/        # Keyword-search engine for data/runbooks/ (connected to chat through search_runbooks)
├── log_engine/            # Log parser, classifier, redaction, and search logic
└── logs/                  # The agent's audit.jsonl log; generated automatically and not TIBCO logs (TIBCO logs are in data/sample_logs/ or the path configured in config.yaml)
```

---

## Installation and Startup (Windows)

1. Make sure **Python 3.10+** is available. The system was tested with `3.10.4`. Create a virtual environment and install dependencies:
   ```powershell
   py -3.10 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install --upgrade pip
   pip install -r requirements.txt
   ```

2. Create `.env` from the template and set `GEMINI_API_KEY`:
   ```powershell
   Copy-Item .env.example .env
   ```

3. Check system readiness:
   ```powershell
   .\.venv\Scripts\python.exe -m app.doctor
   ```

4. Start the interface with the dedicated script:
   - On **Windows**:
     ```powershell
     .\run_ui.ps1
     ```
   - On **Linux**:
     ```bash
     chmod +x run_ui.sh && ./run_ui.sh
     ```
   Or run it directly:
   ```powershell
   .\.venv\Scripts\python.exe -m streamlit run streamlit_app.py --server.address 127.0.0.1 --server.port 8505
   ```

5. Open the browser at: `http://127.0.0.1:8505`

---

## Onboarding a New Company in Five Steps

Configure the system through `config/config.yaml`:

1. Open [config/config.yaml](config/config.yaml) and update `company_name`, `environment` (for example, `PRODUCTION`), and `timezone`.
2. Under `log_sources`, set a source name, the log-directory `path`, and supported `extensions`, such as `[".log", ".txt", ".out", ".json"]`.
3. Confirm the AI model in `llm.model` (for example, `gemini-2.5-flash`) and ensure `GEMINI_API_KEY` is set in `.env`.
4. If `data/sources.json` exists from a previous setup, delete it or refresh it from the interface's **Settings** page so it is regenerated with the new configuration.
5. Run the health check to verify that the paths and parsing configuration work:
   ```powershell
   .\.venv\Scripts\python.exe -m app.doctor
   ```

   See a ready-to-use example for another company at [examples/company_b/config_company_b.yaml](examples/company_b/config_company_b.yaml).

---

## System Health Check

```powershell
.\.venv\Scripts\python.exe -m app.doctor
```

---

## Common Errors and Solutions

| Problem | Cause | Solution |
|---|---|---|
| `HTTP 429` / Gemini quota exhausted | The Google AI Studio free-tier limit was exceeded | The system retries twice (`2s`, `4s`) and then automatically switches to **Demo Fallback**, showing the real logs without hallucination. |
| Network interruption or `HTTP 504` | A `60000ms` timeout occurred or internet access is unavailable | **Demo Fallback** operates the same way; alternatively, change the model in `config/config.yaml`. |
| `No log records were loaded` | The path is missing from `data/sources.json` or `config.yaml` | Check the path on the **Settings** page (`Test Connection`) or run `python -m app.doctor`. |
| The model does not change after updating `.env` | `effective_model_name()` reads `config.yaml` first | Update `llm.model` directly in `config/config.yaml`. |

---

## Limitations and Known Issues

- **`data/sources.json` generation:** It is generated automatically from `config.yaml` the first time and is excluded from Git. If it exists, it may determine log paths even after `config.yaml` is changed.
- **`.env` precedence over `config.yaml`:** In `config/__init__.py`, `.env` takes precedence for `KNOWLEDGE_DIR` and `LOG_DIR`, while `config.yaml` takes precedence for the model name through `effective_model_name()`.
- **Existing but unused functions:** `classify_error()` in `log_engine/classifier.py` and `get_ems_status()` in `integrations/ems_connector.py` exist for future use.
- **Live connectivity:** The system has no live EMS/Hawk/BW5 connection or user authentication, and it remains fully read-only.

---

## Delivery Notes

- **`data/sources.json` precedence:** `data/sources.json` takes precedence over `config/config.yaml` when selecting log paths. Delete it after changing paths in `config.yaml` so it can be regenerated automatically.
- **Number-redaction testing:** The regular expression that redacts 10–15-digit values in `log_engine/redaction.py` may produce false positives, such as for long transaction identifiers. Test it against a customer-log sample before full deployment.
- **Interface authentication:** The Streamlit interface currently has no login or user authentication. Deploy it only inside a secure internal network.
- **Runtime environment:** The current setup is configured and tested on **Windows** (`run_ui.ps1`) and includes `run_ui.sh` for Linux with the same configuration.

For complete architectural details, see [docs/DOCUMENTATION.md](docs/DOCUMENTATION.md).
