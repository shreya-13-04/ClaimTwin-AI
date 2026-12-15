"""ClaimTwin AI Streamlit Dashboard — Team Tensor Titans."""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
import os
import sys
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from frontend.api_client import (  # noqa: E402
    ApiClientError,
    ClaimTwinApiClient,
    DEFAULT_API_BASE_URL,
    DEFAULT_API_PREFIX,
    format_inr,
)

st.set_page_config(
    page_title="ClaimTwin AI | Tensor Titans",
    page_icon="🛡️",
    layout="wide",
    initial_sidebar_state="expanded",
)

CUSTOM_CSS = """
<style>
    .ct-header {
        padding: 1rem 1.25rem;
        border-radius: 0.75rem;
        background: linear-gradient(135deg, #0f172a 0%, #1e3a5f 100%);
        color: #f8fafc;
        margin-bottom: 1.25rem;
        border: 1px solid #334155;
    }
    .ct-header h1 {
        margin: 0;
        font-size: 1.65rem;
        letter-spacing: -0.02em;
    }
    .ct-header p {
        margin: 0.25rem 0 0 0;
        color: #cbd5e1;
        font-size: 0.92rem;
    }
    .ct-badge {
        display: inline-block;
        padding: 0.15rem 0.6rem;
        border-radius: 999px;
        font-size: 0.75rem;
        font-weight: 600;
        background: #0ea5e9;
        color: #082f49;
        margin-left: 0.5rem;
        vertical-align: middle;
    }
</style>
"""


def _render_api_error(exc: ApiClientError, context: str = "Request") -> None:
    """Display clear contextual error banners for API and dependency outages."""
    if exc.status_code == 503:
        if exc.dependency in ("milestone4_extractor", "milestone5_decision_engine"):
            st.warning(f"{context}: {exc.message}")
        else:
            st.error(f"Service Unavailable (503) during {context}: {exc.message}")
    elif exc.status_code == 409:
        st.error(f"Duplicate / Conflict (409) during {context}: {exc.message}")
    elif exc.status_code == 404:
        st.warning(f"Not Found (404) during {context}: {exc.message}")
    else:
        st.error(f"{context} error: {exc.message}")


def _decision_badge(decision: str | None) -> str:
    val = (decision or "unknown").lower()
    if val in ("approve", "approved"):
        return "🟢 APPROVE"
    if val in ("reject", "rejected"):
        return "🔴 REJECT"
    if val == "needs_more_info":
        return "🟡 NEEDS MORE INFO"
    return f"⚪ {val.upper()}"


def _render_header() -> None:
    st.markdown(CUSTOM_CSS, unsafe_allow_html=True)
    st.markdown(
        """
        <div class="ct-header">
            <h1>ClaimTwin AI <span class="ct-badge">Team Tensor Titans</span></h1>
            <p>Auditable Expense Compliance, Digital Twin Simulation &amp; Human-Review Workbench</p>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _render_dashboard(client: ClaimTwinApiClient) -> None:
    st.subheader("Compliance Operations Dashboard")
    col_filter, col_refresh = st.columns([3, 1])
    with col_filter:
        status_opt = st.selectbox(
            "Filter Recent Claims by Status",
            options=["all", "submitted", "under_review", "needs_more_info", "approved", "rejected"],
            index=0,
        )
    with col_refresh:
        st.write("")
        st.button("Refresh Dashboard", use_container_width=True)

    try:
        with st.spinner("Loading live claim statistics from backend..."):
            summary = client.get_dashboard_summary(
                status_filter=None if status_opt == "all" else status_opt,
                limit=30,
            )
    except ApiClientError as exc:
        _render_api_error(exc, "Dashboard load")
        return

    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("Total Claims", summary["total_claims"])
    m2.metric("Approved", summary["approved_count"])
    m3.metric("Rejected", summary["rejected_count"])
    m4.metric("Pending Review", summary["pending_review_count"])
    m5.metric("Active Claimed Spend", format_inr(summary["total_active_amount"]))

    st.divider()
    c_left, c_right = st.columns(2)
    with c_left:
        st.markdown("#### Expense Category Breakdown (Non-Rejected)")
        cat_amounts: dict[str, str] = summary.get("category_amounts", {})
        cat_counts: dict[str, int] = summary.get("category_bill_counts", {})
        if cat_amounts:
            cat_df = pd.DataFrame(
                [
                    {
                        "Category": cat.title(),
                        "Bills": cat_counts.get(cat, 0),
                        "Amount (INR)": float(Decimal(str(amt))),
                        "Formatted": format_inr(amt),
                    }
                    for cat, amt in cat_amounts.items()
                ]
            )
            st.bar_chart(cat_df.set_index("Category")["Amount (INR)"])
            st.dataframe(cat_df[["Category", "Bills", "Formatted"]], use_container_width=True, hide_index=True)
        else:
            st.info("No active category expenditure recorded yet.")

    with c_right:
        st.markdown("#### Claim Status Distribution")
        status_counts: dict[str, int] = summary.get("status_counts", {})
        if status_counts:
            st_df = pd.DataFrame(
                [{"Status": k, "Claims": v} for k, v in status_counts.items()]
            )
            st.bar_chart(st_df.set_index("Status")["Claims"])
            st.dataframe(st_df, use_container_width=True, hide_index=True)
        else:
            st.info("No claims present in database.")

    st.markdown("#### Recent Claims")
    recent = summary.get("recent_claims", [])
    if recent:
        recent_df = pd.DataFrame(
            [
                {
                    "Claim ID": item["claim_id"],
                    "Employee": item["employee_code"],
                    "Department": item["department"],
                    "Status": item["status"],
                    "Policy": item["policy_version"],
                    "Bills": item["bill_count"],
                    "Total": format_inr(item["total_amount"]),
                    "Categories": ", ".join(item["categories"]) or "—",
                    "Submitted": item["submitted_at"][:19].replace("T", " "),
                }
                for item in recent
            ]
        )
        st.dataframe(recent_df, use_container_width=True, hide_index=True)
    else:
        st.info("No claims matched the selected filter.")


def _render_simulation_results(sim: dict[str, Any]) -> None:
    """Render Digital Twin simulation metrics, before/after chart, limits, and warnings."""
    st.markdown("### Read-Only Digital Twin Simulation Results")

    if not sim.get("is_authoritative_decision", False):
        st.warning(
            f"**Provisional Preview Only** (`{sim.get('evaluation_source')}`): "
            f"{sim.get('evaluation_disclaimer')}"
        )

    cur_total = Decimal(str(sim["current_state"]["total_active_amount"]))
    delta_total = Decimal(str(sim["expense_delta"]["total_amount_delta"]))
    proj_total = Decimal(str(sim["projected_state"]["total_active_amount"]))
    overage_val = Decimal(str(sim["overage"]))

    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("Current Active Spend", format_inr(cur_total))
    k2.metric("Candidate Delta", format_inr(delta_total))
    k3.metric("Projected Active Spend", format_inr(proj_total), delta=format_inr(delta_total))
    k4.metric("Policy Overage", format_inr(overage_val))
    k5.metric("Projected Decision", _decision_badge(sim["projected_decision"]))

    # Before vs. After Visualization
    cur_cats = sim["current_state"].get("category_totals", {})
    proj_cats = sim["projected_state"].get("category_totals", {})
    all_cats = sorted(set(cur_cats.keys()) | set(proj_cats.keys()))
    if all_cats:
        st.markdown("#### Before vs. After Expense State (By Category)")
        chart_rows = []
        for cat in all_cats:
            before_amt = Decimal(str(cur_cats.get(cat, {}).get("total_amount", "0.00")))
            after_amt = Decimal(str(proj_cats.get(cat, {}).get("total_amount", "0.00")))
            chart_rows.append(
                {
                    "Category": cat.title(),
                    "Before (Current INR)": float(before_amt),
                    "After (Projected INR)": float(after_amt),
                }
            )
        comp_df = pd.DataFrame(chart_rows).set_index("Category")
        st.bar_chart(comp_df, stack=False)

    # Policy Limits & Remaining Allowance
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("#### Policy Limits & Daily Meal Allowance")
        limits = sim["current_state"]["policy_limits"]
        st.write(
            f"- **Policy Version:** `{limits['policy_version']}` (as of `{limits['reference_date']}`)\n"
            f"- **Daily Meal Cap:** {format_inr(limits.get('meal_daily_cap_inr'))}\n"
            f"- **Hotel Cap (No Approval):** {format_inr(limits.get('hotel_nightly_cap_without_approval_inr'))}/night"
        )
        daily_meals = sim["remaining_allowance"].get("daily_meals", [])
        if daily_meals:
            meal_df = pd.DataFrame(
                [
                    {
                        "Date": d["bill_date"],
                        "Cap": format_inr(d.get("daily_cap")),
                        "Current": format_inr(d["current_amount"]),
                        "Candidate": format_inr(d["candidate_amount"]),
                        "Projected": format_inr(d["projected_amount"]),
                        "Remaining": format_inr(d.get("remaining_allowance")),
                        "Overage": format_inr(d["overage"]),
                        "Within Limit": "✅" if d.get("within_limit") else "❌",
                    }
                    for d in daily_meals
                ]
            )
            st.dataframe(meal_df, use_container_width=True, hide_index=True)

        hotel_stays = sim["remaining_allowance"].get("hotel_stays", [])
        if hotel_stays:
            st.markdown("**Hotel Nightly Checks**")
            st.dataframe(pd.DataFrame(hotel_stays), use_container_width=True, hide_index=True)

    with c2:
        st.markdown("#### Warnings & Triggered Rules")
        dups = sim.get("duplicate_warnings", [])
        if dups:
            for d in dups:
                st.error(f"**Duplicate ({d['severity']} / {d['source']}):** {d['message']}")
        else:
            st.success("No duplicate bill conflicts detected.")

        evs = sim.get("evidence_warnings", [])
        if evs:
            for e in evs:
                st.warning(f"**Evidence ({e['rule_id']}):** {e['message']}")
        else:
            st.success("All checked candidate evidence fields are present.")

        rules = sim.get("triggered_rules", [])
        if rules:
            st.dataframe(pd.DataFrame(rules), use_container_width=True, hide_index=True)

    st.caption(f"Rationale: {sim.get('rationale', '')}")


def _render_submit_and_simulate(client: ClaimTwinApiClient) -> None:
    st.subheader("Submit Claim & Run Read-Only Digital Twin Simulation")
    st.info(
        "Use **Simulate Impact (Read-Only)** to preview expense deltas, allowances, and warnings without writing to PostgreSQL. "
        "Use **Submit Claim** to persist the claim and attach supporting evidence."
    )

    if "bill_rows" not in st.session_state:
        st.session_state["bill_rows"] = 1

    col_add, col_rem, _ = st.columns([1, 1, 4])
    with col_add:
        if st.button("+ Add Bill Line"):
            st.session_state["bill_rows"] += 1
    with col_rem:
        if st.button("- Remove Last Bill") and st.session_state["bill_rows"] > 1:
            st.session_state["bill_rows"] -= 1

    with st.form("claim_submit_sim_form"):
        c1, c2, c3 = st.columns(3)
        employee_code = c1.text_input("Employee Code *", value="DEV-EMP-001")
        policy_version = c2.text_input("Policy Version", value="v1")
        claimed_amount_str = c3.text_input("Total Claimed Amount (INR, optional)", value="")

        d1, d2, d3 = st.columns(3)
        travel_start = d1.date_input("Travel Start Date", value=date(2026, 10, 7))
        travel_end = d2.date_input("Travel End Date", value=date(2026, 10, 7))
        submission_dt = d3.date_input("Submission Date", value=date(2026, 10, 8))

        trip_purpose = st.text_input(
            "Business Trip Purpose *",
            value="Client onboarding workshop in Bengaluru",
        )

        st.markdown("#### Bill Line Items")
        bills_payload: list[dict[str, Any]] = []
        validation_errors: list[str] = []

        for idx in range(st.session_state["bill_rows"]):
            st.markdown(f"**Bill #{idx + 1}**")
            b1, b2, b3, b4 = st.columns(4)
            cat = b1.selectbox(
                "Category",
                options=["meals", "cabs", "hotels", "trains"],
                key=f"cat_{idx}",
            )
            vendor_name = b2.text_input("Vendor Name", value="Metro Food Services", key=f"vnd_{idx}")
            bill_number = b3.text_input("Bill Number", value=f"INV-UI-{idx + 1:03d}", key=f"num_{idx}")
            bill_dt = b4.date_input("Bill Date", value=travel_start, key=f"dt_{idx}")

            b5, b6, b7 = st.columns(3)
            amt_str = b5.text_input("Amount (INR)", value="350.00", key=f"amt_{idx}")
            gst_num = b6.text_input("GSTIN (optional)", value="", key=f"gst_{idx}")
            gst_itemized = b7.checkbox("GST Itemized on Invoice", value=False, key=f"gsti_{idx}")

            supporting_info: dict[str, Any] = {}
            if cat == "cabs":
                s1, s2 = st.columns(2)
                pickup = s1.text_input("Pickup Time (HH:MM)", value="21:30", key=f"cab_t_{idx}")
                airport = s2.checkbox("Airport Travel", value=False, key=f"cab_air_{idx}")
                supporting_info = {"pickup_time": pickup.strip() or None, "is_airport_travel": airport}
            elif cat == "hotels":
                s1, s2, s3, s4 = st.columns(4)
                ci = s1.date_input("Check-In", value=travel_start, key=f"hot_ci_{idx}")
                co = s2.date_input("Check-Out", value=travel_end, key=f"hot_co_{idx}")
                nights = s3.number_input("Nights", min_value=1, value=1, key=f"hot_n_{idx}")
                appr = s4.text_input("Prior Approval Ref", value="", key=f"hot_apr_{idx}")
                supporting_info = {
                    "check_in_date": ci.isoformat(),
                    "check_out_date": co.isoformat(),
                    "nights": int(nights),
                    "prior_approval_ref": appr.strip() or None,
                    "prior_approval_status": "approved" if appr.strip() else "none",
                }
            elif cat == "trains":
                s1, s2 = st.columns(2)
                pnr = s1.text_input("Ticket / PNR", value="PNR100200", key=f"trn_pnr_{idx}")
                route = s2.text_input("Route", value="BLR -> HYD", key=f"trn_rt_{idx}")
                supporting_info = {
                    "ticket_number": pnr.strip() or None,
                    "route": route.strip() or None,
                    "ticket_travel_date": bill_dt.isoformat(),
                }

            parsed_amt: str | None = None
            if amt_str.strip():
                try:
                    amt_dec = Decimal(amt_str.strip())
                    if amt_dec < Decimal("0"):
                        validation_errors.append(f"Bill #{idx + 1} amount must be non-negative.")
                    else:
                        parsed_amt = f"{amt_dec:.2f}"
                except InvalidOperation:
                    validation_errors.append(f"Bill #{idx + 1} amount '{amt_str}' is not a valid decimal.")
            if cat == "hotels" and parsed_amt is not None:
                supporting_info["nightly_rate"] = str(
                    Decimal(parsed_amt) / Decimal(int(nights))
                )
            bills_payload.append(
                {
                    "bill_code": f"UI-BILL-{idx + 1}",
                    "vendor_name": vendor_name.strip() or None,
                    "bill_number": bill_number.strip() or None,
                    "bill_date": bill_dt.isoformat(),
                    "amount": parsed_amt,
                    "category": cat,
                    "gst_number": gst_num.strip() or None,
                    "gst_itemized": gst_itemized,
                    "supporting_info": supporting_info,
                    "extraction_status": "complete" if (vendor_name.strip() and parsed_amt) else "incomplete",
                }
            )

        uploaded_file = st.file_uploader(
            "Supporting Bill Document (TXT, PDF, PNG, JPG — max 10 MB)",
            type=["txt", "pdf", "png", "jpg", "jpeg", "webp"],
        )

        btn_sim, btn_sub = st.columns(2)
        run_sim = btn_sim.form_submit_button("Simulate Impact (Read-Only Twin)", use_container_width=True)
        run_submit = btn_sub.form_submit_button("Submit Claim (Persist to DB)", type="primary", use_container_width=True)

    if run_sim or run_submit:
        if not employee_code.strip():
            validation_errors.append("Employee Code is required.")
        if travel_end < travel_start:
            validation_errors.append("Travel End Date must be on or after Travel Start Date.")
        if claimed_amount_str.strip():
            try:
                if Decimal(claimed_amount_str.strip()) < Decimal("0"):
                    validation_errors.append("Claimed amount must be non-negative.")
            except InvalidOperation:
                validation_errors.append("Claimed amount must be a valid decimal.")

        if validation_errors:
            for err in validation_errors:
                st.error(err)
            return

        payload = {
            "employee_code": employee_code.strip(),
            "policy_version": policy_version.strip() or "v1",
            "trip_purpose": trip_purpose.strip(),
            "travel_start_date": travel_start.isoformat(),
            "travel_end_date": travel_end.isoformat(),
            "submission_date": submission_dt.isoformat(),
            "currency": "INR",
            "claimed_amount": claimed_amount_str.strip() or None,
            "bills": bills_payload,
        }

        if run_sim:
            try:
                with st.spinner("Running read-only Digital Twin simulation..."):
                    sim_result = client.simulate_claim(
                        {**payload, "currency": "INR"}
                    )
                st.session_state["last_simulation"] = sim_result
            except ApiClientError as exc:
                _render_api_error(exc, "Simulation")

        if run_submit:
            try:
                with st.spinner("Submitting claim atomically..."):
                    created = client.submit_claim(payload)
                st.session_state["last_submitted_claim"] = created
                st.success(
                    f"Claim `{created['claim_id']}` submitted with status `{created['status']}`."
                )
                if uploaded_file is not None:
                    with st.spinner("Uploading and associating supporting bill evidence..."):
                        up_res = client.upload_claim_document(
                            created["claim_id"],
                            filename=uploaded_file.name,
                            content_type=uploaded_file.type or "application/octet-stream",
                            raw_bytes=uploaded_file.getvalue(),
                        )
                    st.info(
                        f"Evidence `{up_res['original_filename']}` preserved "
                        f"(`{up_res['relative_path']}`)."
                    )
                    # Refresh claim detail with uploaded document metadata.
                    st.session_state["last_submitted_claim"] = client.get_claim_detail(
                        created["claim_id"]
                    )
            except ApiClientError as exc:
                _render_api_error(exc, "Claim submission")

    if "last_simulation" in st.session_state:
        st.divider()
        _render_simulation_results(st.session_state["last_simulation"])

    if "last_submitted_claim" in st.session_state:
        st.divider()
        claim_det = st.session_state["last_submitted_claim"]
        cid = claim_det["claim_id"]
        st.markdown(f"### Submitted Claim Lifecycle (`{cid}`)")
        st.write(
            f"**Status:** `{claim_det['status']}` | "
            f"**Total Bills:** {format_inr(claim_det['total_bill_amount'])}"
        )

        act1, act2 = st.columns(2)
        if act1.button("Run Document Extraction (M4)", key="btn_m4_extract"):
            try:
                with st.spinner("Calling Milestone 4 extractor..."):
                    ext_res = client.extract_claim(cid)
                st.success(f"Extraction finished: `{ext_res['extraction_status']}`")
                st.json(ext_res)
                st.session_state["last_submitted_claim"] = client.get_claim_detail(cid)
            except ApiClientError as exc:
                _render_api_error(exc, "Milestone 4 Extraction")

        if act2.button("Run Compliance Evaluation (M5)", key="btn_m5_eval"):
            try:
                with st.spinner("Calling Milestone 5 decision engine..."):
                    eval_res = client.evaluate_claim(cid)
                st.success(
                    f"Decision: {_decision_badge(eval_res['decision'])} "
                    f"(Rules: {', '.join(eval_res['rule_ids'])})"
                )
                st.json(eval_res)
                st.session_state["last_submitted_claim"] = client.get_claim_detail(cid)
            except ApiClientError as exc:
                _render_api_error(exc, "Milestone 5 Evaluation")

        if claim_det.get("uploaded_documents"):
            st.markdown("**Uploaded Evidence Files**")
            st.dataframe(pd.DataFrame(claim_det["uploaded_documents"]), use_container_width=True, hide_index=True)

        if claim_det.get("bills"):
            st.markdown("**Extracted / Stored Bills**")
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            "Vendor": b["vendor_name"],
                            "Bill #": b["bill_number"],
                            "Date": b["bill_date"],
                            "Category": b["category"],
                            "Amount": format_inr(b["amount"]),
                            "GSTIN": b.get("gst_number") or "—",
                        }
                        for b in claim_det["bills"]
                    ]
                ),
                use_container_width=True,
                hide_index=True,
            )

        if claim_det.get("decisions"):
            st.markdown("**Compliance Decisions & Rule Citations**")
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            "Source": d["decision_source"],
                            "Decision": _decision_badge(d["api_decision"]),
                            "Rules": ", ".join(d["rule_ids"]),
                            "Reason": d["reason"],
                            "Timestamp": d["created_at"][:19].replace("T", " "),
                        }
                        for d in claim_det["decisions"]
                    ]
                ),
                use_container_width=True,
                hide_index=True,
            )


def _render_employee_twin_explorer(client: ClaimTwinApiClient) -> None:
    st.subheader("Employee Digital Twin Explorer (Read-Only)")
    c1, c2, c3 = st.columns([2, 1, 1])
    emp_code = c1.text_input("Employee Code", value="DEV-EMP-001", key="exp_emp")
    pol_ver = c2.text_input("Policy Version", value="v1", key="exp_pol")
    ref_dt = c3.date_input("As-Of Date", value=date(2026, 10, 31), key="exp_dt")

    if st.button("Load Employee Twin State", type="primary"):
        if not emp_code.strip():
            st.error("Employee Code is required.")
            return
        try:
            with st.spinner("Loading read-only employee expense state..."):
                state = client.get_employee_expense_state(
                    emp_code.strip(),
                    policy_version=pol_ver.strip() or "v1",
                    as_of_date=ref_dt.isoformat(),
                )
            st.session_state["explorer_state"] = state
        except ApiClientError as exc:
            _render_api_error(exc, "Employee Twin lookup")

    state = st.session_state.get("explorer_state")
    if not state:
        return

    st.markdown(
        f"**Profile:** `{state['employee_code']}` | Grade: `{state['grade']}` | "
        f"Department: `{state['department']}`"
    )
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Active Claims", state["active_claim_count"])
    m2.metric("Active Bills", state["active_bill_count"])
    m3.metric("Rejected Claims (Excluded)", state["rejected_claim_count"])
    m4.metric("Active Total Spend", format_inr(state["total_active_amount"]))

    left, right = st.columns(2)
    with left:
        st.markdown("#### Category-Wise Active Expenses")
        cats = state.get("category_totals", {})
        if cats:
            cat_df = pd.DataFrame(
                [
                    {
                        "Category": k.title(),
                        "Bills": v["bill_count"],
                        "Total (INR)": float(Decimal(str(v["total_amount"]))),
                        "Formatted": format_inr(v["total_amount"]),
                    }
                    for k, v in cats.items()
                ]
            )
            st.bar_chart(cat_df.set_index("Category")["Total (INR)"])
            st.dataframe(cat_df[["Category", "Bills", "Formatted"]], use_container_width=True, hide_index=True)
        else:
            st.info("No active category expenses.")

    with right:
        st.markdown("#### Date-Wise Active Expenses")
        daily = state.get("daily_totals", [])
        if daily:
            day_df = pd.DataFrame(
                [
                    {
                        "Date": d["expense_date"],
                        "Bills": d["bill_count"],
                        "Total (INR)": float(Decimal(str(d["total_amount"]))),
                        "Formatted": format_inr(d["total_amount"]),
                    }
                    for d in daily
                ]
            )
            st.bar_chart(day_df.set_index("Date")["Total (INR)"])
            st.dataframe(day_df[["Date", "Bills", "Formatted"]], use_container_width=True, hide_index=True)
        else:
            st.info("No date-wise active expenses.")

    st.markdown("#### Active Policy Limits")
    limits = state["policy_limits"]
    st.write(
        f"- **Policy Version:** `{limits['policy_version']}` (`{len(limits['active_rule_numbers'])}` active rules)\n"
        f"- **Meal Daily Cap:** {format_inr(limits.get('meal_daily_cap_inr'))}\n"
        f"- **Hotel Nightly Cap (Without Approval):** {format_inr(limits.get('hotel_nightly_cap_without_approval_inr'))}\n"
        f"- **Cab Eligible Window:** `{limits.get('cab_eligible_after_hour')}:00` – `{limits.get('cab_eligible_before_hour')}:00` (Airport allowed: `{limits.get('cab_allow_airport_travel')}`)"
    )

    st.divider()
    st.markdown("#### Historical Baseline (`claim_history` — Strictly Separate from Active Limits)")
    hist = state["historical_baseline"]
    h1, h2, h3 = st.columns(3)
    h1.metric("Historical Records", hist["record_count"])
    h2.metric("Historical Total", format_inr(hist["total_amount"]))
    h3.metric(
        "Date Span",
        f"{hist['date_range_start']} to {hist['date_range_end']}"
        if hist.get("date_range_start")
        else "—",
    )


def _render_human_review_and_audit(client: ClaimTwinApiClient) -> None:
    st.subheader("Human Review Queue & Chronological Audit Trail")
    st.caption(
        "Local hackathon review mode (unauthenticated reviewer identity field). "
        "Original automated decisions are permanently preserved on every override."
    )

    c_filt, c_btn = st.columns([3, 1])
    with c_filt:
        selected_statuses = st.multiselect(
            "Queue Status Filter",
            options=["needs_more_info", "under_review", "submitted", "approved", "rejected"],
            default=["needs_more_info", "under_review", "submitted"],
        )
    with c_btn:
        st.write("")
        st.button("Refresh Queue", use_container_width=True)

    try:
        with st.spinner("Loading human-review queue..."):
            queue = client.get_review_queue(statuses=selected_statuses or None)
    except ApiClientError as exc:
        _render_api_error(exc, "Review queue load")
        return

    items = queue.get("items", [])
    st.metric("Claims in Queue", queue.get("total_count", len(items)))

    if not items:
        st.info("No claims currently match the selected review queue filter.")
        return

    queue_df = pd.DataFrame(
        [
            {
                "Claim ID": it["claim_id"],
                "Employee": it["employee_code"],
                "Status": it["status"],
                "Bills": it["bill_count"],
                "Amount": format_inr(it["total_amount"]),
                "Original Automated": (
                    it["original_automated_decision"]["api_decision"]
                    if it.get("original_automated_decision")
                    else "none"
                ),
                "Purpose": it["trip_purpose"][:50],
            }
            for it in items
        ]
    )
    st.dataframe(queue_df, use_container_width=True, hide_index=True)

    claim_options = {
        f"{it['employee_code']} | {it['status']} | {format_inr(it['total_amount'])} | {it['claim_id']}": it["claim_id"]
        for it in items
    }
    selected_label = st.selectbox("Select Claim to Inspect & Review", options=list(claim_options.keys()))
    selected_id = claim_options[selected_label]

    try:
        with st.spinner("Loading full claim evidence, decisions, and audit history..."):
            detail = client.get_claim_detail(selected_id)
    except ApiClientError as exc:
        _render_api_error(exc, "Claim inspection")
        return

    st.divider()
    st.markdown(f"### Claim Inspection: `{detail['claim_id']}`")
    col_a, col_b, col_c = st.columns(3)
    col_a.write(
        f"**Employee:** `{detail['employee']['employee_code']}` "
        f"({detail['employee']['grade']} / {detail['employee']['department']})"
    )
    col_b.write(f"**Current Status:** `{detail['status']}` | **Policy:** `{detail['policy_version']}`")
    col_c.write(f"**Total Bill Amount:** {format_inr(detail['total_bill_amount'])}")

    orig_auto = detail.get("original_automated_decision")
    if orig_auto:
        st.info(
            f"**Preserved Original Automated Decision:** {_decision_badge(orig_auto['api_decision'])} "
            f"| Rules: `{', '.join(orig_auto['rule_ids'])}` | Reason: {orig_auto['reason']}"
        )
    else:
        st.info("**Original Automated Decision:** None recorded yet.")

    if detail.get("bills"):
        st.markdown("#### Supporting Bills & Extracted Evidence")
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Vendor": b["vendor_name"],
                        "Bill #": b["bill_number"],
                        "Date": b["bill_date"],
                        "Category": b["category"],
                        "Amount": format_inr(b["amount"]),
                        "GSTIN": b.get("gst_number") or "—",
                        "Raw Extraction": str(b.get("raw_extraction") or {}),
                    }
                    for b in detail["bills"]
                ]
            ),
            use_container_width=True,
            hide_index=True,
        )

    if detail.get("uploaded_documents"):
        st.markdown("#### Uploaded Supporting Documents")
        st.dataframe(pd.DataFrame(detail["uploaded_documents"]), use_container_width=True, hide_index=True)

    if detail.get("incomplete_bill_notices"):
        st.markdown("#### Incomplete Evidence Notices")
        for notice in detail["incomplete_bill_notices"]:
            st.warning(f"Missing fields: {notice.get('missing_fields', [])}")

    st.markdown("#### Submit Human Review / Override")
    with st.form(f"review_form_{selected_id}"):
        r1, r2, r3 = st.columns(3)
        reviewer_name = r1.text_input("Reviewer Name *", value="compliance.reviewer")
        review_decision = r2.selectbox(
            "Review Decision *",
            options=["approve", "reject", "needs_more_info"],
        )
        rule_ids_str = r3.text_input("Cited Rule IDs (comma-separated)", value="GEN-04")
        rationale = st.text_area(
            "Reviewer Rationale * (mandatory for audit log)",
            placeholder="Explain why this claim is approved, rejected, or held for more information...",
        )
        submit_rev = st.form_submit_button("Record Human Review Decision", type="primary")

    if submit_rev:
        if not reviewer_name.strip() or len(rationale.strip()) < 3:
            st.error("Reviewer Name and a meaningful Rationale (at least 3 characters) are required.")
        else:
            rule_ids = [r.strip() for r in rule_ids_str.split(",") if r.strip()]
            try:
                with st.spinner("Recording atomic human-review decision and audit event..."):
                    rev_res = client.submit_human_review(
                        selected_id,
                        {
                            "reviewer_name": reviewer_name.strip(),
                            "decision": review_decision,
                            "rationale": rationale.strip(),
                            "rule_ids": rule_ids,
                        },
                    )
                override_note = "OVERRIDE recorded" if rev_res["is_override"] else "Review confirmed"
                st.success(
                    f"{override_note}: Claim status updated to `{rev_res['updated_claim_status']}` "
                    f"(Audit Event `{rev_res['audit_event_id']}`)."
                )
                st.rerun()
            except ApiClientError as exc:
                _render_api_error(exc, "Human review submission")

    st.markdown("#### Chronological Decision & Audit History")
    if detail.get("decisions"):
        st.markdown("**Decision History (Automated + Human Reviews)**")
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Source": d["decision_source"],
                        "Reviewer": d.get("reviewer_name") or "—",
                        "Decision": _decision_badge(d["api_decision"]),
                        "Rules": ", ".join(d["rule_ids"]),
                        "Reason / Rationale": d["reason"],
                        "Timestamp": d["created_at"][:19].replace("T", " "),
                    }
                    for d in detail["decisions"]
                ]
            ),
            use_container_width=True,
            hide_index=True,
        )

    if detail.get("audit_events"):
        st.markdown("**Immutable Audit Trail**")
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Event Type": ev["event_type"],
                        "Actor": ev["actor"],
                        "Payload": str(ev["event_payload"]),
                        "Timestamp": ev["created_at"][:19].replace("T", " "),
                    }
                    for ev in detail["audit_events"]
                ]
            ),
            use_container_width=True,
            hide_index=True,
        )


def main() -> None:
    _render_header()

    with st.sidebar:
        st.markdown("### Navigation")
        view = st.radio(
            "Select View",
            options=[
                "Dashboard",
                "Submit & Simulate",
                "Employee Twin Explorer",
                "Human Review & Audit History",
            ],
            label_visibility="collapsed",
        )
        st.divider()
        st.markdown("### Backend Connection")
        api_base = st.text_input("API Base URL", value=DEFAULT_API_BASE_URL)
        api_prefix = st.text_input("API Prefix", value=DEFAULT_API_PREFIX)
        client = ClaimTwinApiClient(base_url=api_base, api_prefix=api_prefix)
        try:
            health = client.get_health()
            st.success(f"API Online: `{health.get('status', 'healthy')}`")
        except ApiClientError as exc:
            st.error(f"API Offline: {exc.message}")

        st.divider()
        st.caption("ClaimTwin AI • Team Tensor Titans")

    if view == "Dashboard":
        _render_dashboard(client)
    elif view == "Submit & Simulate":
        _render_submit_and_simulate(client)
    elif view == "Employee Twin Explorer":
        _render_employee_twin_explorer(client)
    elif view == "Human Review & Audit History":
        _render_human_review_and_audit(client)


if __name__ == "__main__":
    main()
