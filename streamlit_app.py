"""Streamlit web UI for AI troubleshooting chat, live log browsing, and settings."""
from __future__ import annotations

from datetime import date
from typing import Any

import streamlit as st

from agent.agent import chat
from agent.client import test_gemini_connection
from config import EMS_HOST, EMS_PORT, EMS_TLS_ENABLED, EMS_USERNAME, effective_model_name
from integrations.ems_connector import EMSConnectionConfig, test_ems_connection
from integrations.sources import (
    LogDataSource,
    add_or_update_source,
    get_active_source_summary,
    load_sources,
    save_sources,
    test_source_connection,
)
from log_engine.search import clear_log_cache, get_last_logs, get_logs_by_date, search_logs

st.set_page_config(
    page_title="TIBCO AI LOG ASSISTANT",
    page_icon="🛡️",
    layout="wide",
    initial_sidebar_state="expanded",
)


def _init_state() -> None:
    if "messages" not in st.session_state:
        st.session_state.messages = []
    if "model_status" not in st.session_state:
        st.session_state.model_status = {"connected": None, "status": "Not Tested", "model": effective_model_name()}
    if "ems_status" not in st.session_state:
        st.session_state.ems_status = {
            "connected": False,
            "status": "Not Configured" if not EMS_HOST else "Not Tested",
        }
    if "ems_cfg" not in st.session_state:
        st.session_state.ems_cfg = {
            "host": EMS_HOST,
            "port": EMS_PORT,
            "username": EMS_USERNAME,
            "password": "",
            "tls_enabled": EMS_TLS_ENABLED,
        }
    if "local_api_url" not in st.session_state:
        st.session_state.local_api_url = "http://127.0.0.1:8000"
    if "pending_prompt" not in st.session_state:
        st.session_state.pending_prompt = None


def _fetch_logs_for_tool_call(tool_call: dict[str, Any]) -> list[dict[str, Any]]:
    """Re-query the exact tool arguments (using cache) to display retrieved log rows."""
    name = tool_call.get("name")
    args = tool_call.get("arguments") or {}
    try:
        if name == "get_last_logs":
            return get_last_logs(**args).get("records", [])
        if name == "search_logs":
            return search_logs(**args).get("records", [])
        if name == "get_logs_by_date":
            return get_logs_by_date(**args).get("records", [])
    except Exception:
        return []
    return []


def _render_sidebar() -> str:
    with st.sidebar:
        st.title("TIBCO AI LOG ASSISTANT")
        st.caption("Read-only BW5, EMS, Hawk & Linux Log Intelligence")
        st.divider()

        page = st.radio(
            "Navigation",
            options=["Chat", "Live Logs", "Settings"],
            label_visibility="collapsed",
        )
        st.divider()

        st.subheader("System Status")
        # Gemini Model Status
        m_status = st.session_state.model_status
        if m_status.get("connected") is True:
            st.success(f"Gemini Model: Connected\n`{m_status.get('model')}`")
        elif m_status.get("connected") is False:
            st.warning(f"Gemini Model: {m_status.get('status')}\n`{m_status.get('model')}`")
        else:
            st.info(f"Gemini Model: {m_status.get('status')}\n`{m_status.get('model')}`")

        # Current Log Source
        active_source = get_active_source_summary()
        st.caption("**Current Log Source**")
        st.code(active_source, language=None)
        if "DEMO" in active_source.upper() or "SAMPLE" in active_source.upper():
            st.caption("Sample/Demo log mode active (not live production).")

        # Connection Status (Log Source + EMS)
        ems_status = st.session_state.ems_status
        ems_label = ems_status.get("status", "Not Configured")
        if ems_status.get("connected"):
            st.success(f"EMS: Connected")
        else:
            st.caption(f"EMS Status: **{ems_label}**")

        if page == "Chat":
            st.divider()
            st.subheader("Quick Prompts")
            quick_prompts = [
                "Show me the last 10 logs.",
                "Find JMS errors.",
                "Analyze recent BW5 failures.",
                "Find logs from November 4.",
                "What is the probable root cause of the 2026-11-04 incident?",
                "Recommend a solution for the OutOfMemoryError.",
            ]
            for qp in quick_prompts:
                if st.button(qp, use_container_width=True):
                    st.session_state.pending_prompt = qp
                    st.rerun()

            if st.session_state.messages:
                if st.button("Clear Chat", use_container_width=True):
                    st.session_state.messages = []
                    st.rerun()

    return page


def _render_assistant_message(msg: dict[str, Any]) -> None:
    if msg.get("mode") == "demo_fallback":
        st.warning(
            f"Live Gemini API is currently unavailable ({msg.get('llm_error', 'connection/quota error')}). "
            "Showing real retrieved logs via Python tools without fabricated AI reasoning."
        )
    st.markdown(msg["content"])

    tool_calls = msg.get("tool_calls") or []
    retrieved_records = msg.get("retrieved_records") or []
    if tool_calls or retrieved_records:
        with st.expander(f"Retrieved Logs & Tool Calls ({len(retrieved_records)} record(s))", expanded=False):
            if tool_calls:
                st.caption("Executed Tools")
                st.json(tool_calls)
            if retrieved_records:
                rows = [
                    {
                        "Event ID": r.get("event_id"),
                        "Timestamp": r.get("timestamp"),
                        "Server": r.get("server") or "N/A",
                        "Component": r.get("component") or r.get("category"),
                        "Severity": r.get("severity"),
                        "Message": r.get("message") or "",
                    }
                    for r in retrieved_records
                ]
                st.dataframe(rows, use_container_width=True, hide_index=True)


def _render_chat_page() -> None:
    st.header("AI Troubleshooting Chat")
    st.caption("Ask about BW5 exceptions, EMS/JMS failures, Java stack traces, or incident timelines.")

    for msg in st.session_state.messages:
        with st.chat_message(msg["role"]):
            if msg["role"] == "assistant":
                _render_assistant_message(msg)
            else:
                st.markdown(msg["content"])

    user_prompt = st.chat_input("Ask a question about your TIBCO logs (e.g., Find logs from November 4)...")
    if not user_prompt and st.session_state.pending_prompt:
        user_prompt = st.session_state.pending_prompt
        st.session_state.pending_prompt = None

    if user_prompt:
        st.session_state.messages.append({"role": "user", "content": user_prompt})
        with st.chat_message("user"):
            st.markdown(user_prompt)

        history = [
            {"role": m["role"], "content": m["content"]}
            for m in st.session_state.messages[:-1]
            if m["role"] in {"user", "assistant"}
        ]

        with st.chat_message("assistant"):
            with st.spinner("Investigating configured logs..."):
                try:
                    result = chat(user_prompt, history=history)
                except Exception as exc:
                    st.error(f"Agent execution error: {exc}")
                    return

            if result.get("mode") == "rejected":
                with st.chat_message("assistant"):
                    st.error(result.get("answer", "Request rejected."))
                return  # do not add to history

            if result.get("mode") == "live":
                st.session_state.model_status = {
                    "connected": True,
                    "status": "Connected",
                    "model": result.get("model", effective_model_name()),
                }
            elif result.get("mode") == "demo_fallback":
                st.session_state.model_status = {
                    "connected": False,
                    "status": "Unavailable (Demo Fallback)",
                    "model": effective_model_name(),
                }

            tool_calls = result.get("tool_calls") or []
            retrieved_records: list[dict[str, Any]] = []
            seen_ids: set[str] = set()
            for tc in tool_calls:
                for rec in _fetch_logs_for_tool_call(tc):
                    eid = rec.get("event_id")
                    if eid and eid not in seen_ids:
                        seen_ids.add(eid)
                        retrieved_records.append(rec)

            assistant_entry = {
                "role": "assistant",
                "content": result.get("answer", ""),
                "mode": result.get("mode", "live"),
                "llm_error": result.get("llm_error"),
                "tool_calls": tool_calls,
                "retrieved_records": retrieved_records,
            }
            _render_assistant_message(assistant_entry)
            st.session_state.messages.append(assistant_entry)


def _render_live_logs_page() -> None:
    st.header("Live Logs")
    st.caption(f"Active source: `{get_active_source_summary()}` (read-only)")

    col1, col2, col3 = st.columns([2, 1, 1])
    with col1:
        query = st.text_input("Search", placeholder="Keyword, exception, or application (e.g., JMSConnectionException)")
    with col2:
        severity = st.selectbox("Severity", options=["ALL", "ERROR", "WARN", "INFO", "FATAL", "CRITICAL"])
    with col3:
        server = st.text_input("Server", placeholder="e.g. MTB01 or REC01")

    use_date_filter = st.checkbox("Filter by Date Range", value=False)
    start_date_val: date | None = None
    end_date_val: date | None = None
    if use_date_filter:
        dcol1, dcol2 = st.columns(2)
        with dcol1:
            start_date_val = st.date_input("Start Date", value=date(2026, 11, 4))
        with dcol2:
            end_date_val = st.date_input("End Date", value=date(2026, 11, 25))

    if use_date_filter and start_date_val and end_date_val:
        res = get_logs_by_date(
            start_date=start_date_val.isoformat(),
            end_date=end_date_val.isoformat(),
            limit=100,
        )
        records = res.get("records", [])
        if query.strip():
            q_cf = query.strip().casefold()
            records = [r for r in records if q_cf in (r.get("message") or "").casefold()]
        if severity != "ALL":
            records = [r for r in records if (r.get("severity") or "").upper() == severity]
        if server.strip():
            srv_cf = server.strip().casefold()
            records = [r for r in records if (r.get("server") or "").casefold() == srv_cf]
    else:
        res = search_logs(
            query=query.strip(),
            limit=100,
            severity=None if severity == "ALL" else severity,
            server=server.strip() or None,
        )
        records = res.get("records", [])

    st.caption(f"Showing {len(records)} event(s)")
    table_rows = [
        {
            "Timestamp": r.get("timestamp"),
            "Server": r.get("server") or "N/A",
            "Component": r.get("component") or r.get("category") or "UNKNOWN",
            "Severity": r.get("severity"),
            "Message": r.get("message"),
        }
        for r in records
    ]
    st.dataframe(table_rows, use_container_width=True, hide_index=True)


def _render_settings_page() -> None:
    st.header("Settings")

    tab_sources, tab_ems, tab_model = st.tabs(["Log Sources", "EMS Settings", "AI Model"])

    # --- Tab 1: Log Sources ---
    with tab_sources:
        st.subheader("Configured Log Sources")
        sources = load_sources()
        edited_sources: list[dict[str, Any]] = []
        for idx, src in enumerate(sources):
            with st.container(border=True):
                c1, c2, c3 = st.columns([3, 2, 1])
                with c1:
                    st.markdown(f"**{src.get('source_name')}** (`{src.get('source_type')}`)")
                    st.caption(f"Server: `{src.get('server_name')}` | Env: `{src.get('environment')}` | Path: `{src.get('log_folder_path')}`")
                with c2:
                    enabled = st.checkbox("Enabled", value=bool(src.get("enabled", True)), key=f"src_en_{idx}")
                    src["enabled"] = enabled
                with c3:
                    if st.button("Test", key=f"src_test_{idx}", use_container_width=True):
                        test_res = test_source_connection(source_id=src.get("source_id"))
                        if test_res.get("connected"):
                            st.success(f"OK ({test_res.get('matching_files_count')} files)")
                        else:
                            st.error(test_res.get("message", "Connection failed"))
                edited_sources.append(src)

        if st.button("Save Configuration", type="primary"):
            save_sources(edited_sources)
            clear_log_cache()
            st.success("Log source configuration saved and cache refreshed.")
            st.rerun()

        st.divider()
        st.subheader("Add Log Source")
        with st.form("add_source_form"):
            source_name = st.text_input("Source Name", placeholder="e.g. Production BW5 MTB01 Logs")
            source_type = st.selectbox("Source Type", ["bw5_logs", "ems_logs", "hawk_logs", "linux_logs", "tra_logs"])
            server_name = st.text_input("Server Name", placeholder="e.g. MTB01")
            environment = st.selectbox("Environment", ["DEMO", "UAT", "PRODUCTION"])
            log_folder_path = st.text_input("Log Folder Path", placeholder="e.g. D:/tibco_logs/bw5")

            col_add, col_test = st.columns(2)
            with col_add:
                submitted_add = st.form_submit_button("Add Source", use_container_width=True)
            with col_test:
                submitted_test = st.form_submit_button("Test Connection", use_container_width=True)

        if submitted_test:
            res = test_source_connection(log_folder_path=log_folder_path)
            if res.get("connected"):
                st.success(f"Readable: found {res.get('matching_files_count')} matching log file(s) in `{res.get('path')}`.")
            else:
                st.error(res.get("message", "Failed to read log folder path."))

        if submitted_add:
            if not source_name.strip() or not log_folder_path.strip():
                st.error("Source Name and Log Folder Path are required.")
            else:
                new_src = LogDataSource(
                    source_name=source_name.strip(),
                    source_type=source_type,
                    server_name=server_name.strip() or "UNKNOWN",
                    environment=environment,
                    log_folder_path=log_folder_path.strip(),
                    enabled=True,
                    read_only=True,
                )
                add_or_update_source(new_src)
                clear_log_cache()
                st.success(f"Added source '{new_src.source_name}'. Log search now uses enabled sources.")
                st.rerun()

    # --- Tab 2: EMS Settings ---
    with tab_ems:
        st.subheader("EMS Connection Settings (Read-Only)")
        ems_cfg = st.session_state.ems_cfg
        host = st.text_input("EMS Host", value=ems_cfg["host"], placeholder="e.g. ems-prod.company.local")
        port = st.number_input("EMS Port", min_value=1, max_value=65535, value=int(ems_cfg["port"]))
        username = st.text_input("Username", value=ems_cfg["username"], placeholder="Read-only EMS user")
        password = st.text_input("Password", value=ems_cfg["password"], type="password")
        tls_enabled = st.checkbox("TLS Enabled", value=bool(ems_cfg["tls_enabled"]))

        st.session_state.ems_cfg = {
            "host": host,
            "port": int(port),
            "username": username,
            "password": password,
            "tls_enabled": tls_enabled,
        }

        if st.button("Test Connection", key="test_ems_btn"):
            cfg = EMSConnectionConfig(
                host=host,
                port=int(port),
                username=username,
                password=password,
                tls_enabled=tls_enabled,
            )
            res = test_ems_connection(cfg)
            if res.get("connected"):
                st.session_state.ems_status = {"connected": True, "status": "Connected"}
                st.success(f"Connected ({res.get('status')}): {res.get('note', '')}")
            else:
                status_label = "Not Configured" if res.get("status") == "not_configured" else "Disconnected"
                st.session_state.ems_status = {"connected": False, "status": status_label}
                st.warning(res.get("message", "EMS is not configured."))

        current_ems = st.session_state.ems_status
        if current_ems.get("connected"):
            st.info("Current EMS Status: **Connected**")
        else:
            st.info(f"Current EMS Status: **{current_ems.get('status', 'Not Configured')}**")

    # --- Tab 3: AI Model ---
    with tab_model:
        st.subheader("Gemini Model Configuration")
        st.text_input("Gemini Model", value=effective_model_name(), disabled=True)
        local_url = st.text_input("Local API URL", value=st.session_state.local_api_url)
        st.session_state.local_api_url = local_url

        m_status = st.session_state.model_status
        st.write(f"**Model Status:** {m_status.get('status')}")

        if st.button("Test Model", type="primary"):
            with st.spinner("Testing Google Gemini API..."):
                res = test_gemini_connection()
            st.session_state.model_status = res
            if res.get("connected"):
                st.success(f"Connected to `{res.get('model')}` (Reply: `{res.get('reply')}`)")
            else:
                st.error(f"Status: {res.get('status')} — {res.get('error')}")


def main() -> None:
    _init_state()
    page = _render_sidebar()
    if page == "Chat":
        _render_chat_page()
    elif page == "Live Logs":
        _render_live_logs_page()
    elif page == "Settings":
        _render_settings_page()


if __name__ == "__main__":
    main()
