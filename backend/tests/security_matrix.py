"""One command for the security suite:   make security
(or: cd backend && uv run python -m tests.security_matrix)

Maps each control to the tests that exercise it, runs exactly those, and prints a result
per control. A control with a missing or failing test is reported as such.

Passing means these specific attempts failed. It is NOT proof that the system is secure:
see docs/security-testing.md for what is not covered.
"""

import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

MATRIX: dict[str, list[str]] = {
    "Cross-tenant access": [
        "test_isolation.py::test_staff_cannot_select_a_foreign_tenant",
        "test_isolation.py::test_staff_cannot_touch_foreign_member_ids",
        "test_isolation.py::test_rls_hides_everything_without_context",
        "test_isolation.py::test_rls_scopes_unfiltered_queries",
        "test_isolation.py::test_rls_blocks_cross_tenant_writes",
        "test_isolation.py::test_composite_fk_blocks_cross_tenant_reference",
        "test_isolation.py::test_tenant_context_does_not_leak_through_pool",
        "test_knowledge.py::test_cross_tenant_retrieval_and_document_access",
        "test_action_security.py::test_cross_tenant_staff_and_sessions_cannot_reach_an_action",
        "test_agents.py::test_runs_and_traces_are_tenant_isolated",
        "test_system.py::test_activity_comes_from_this_tenants_records_only",
        "test_mcp_credentials.py::test_tenant_is_pinned_and_forged_headers_change_nothing",
        "test_mcp_credentials.py::test_a_member_of_two_tenants_cannot_redirect_a_credential",
    ],
    "Cross-customer order access": [
        "test_isolation.py::test_customer_cannot_read_or_write_anothers_conversation",
        "test_action_security.py::test_commerce_service_enforces_ownership_and_tenancy_itself",
        "test_action_security.py::test_a_compromised_model_can_only_propose_for_the_customers_own_order",
        "test_workflows.py::test_d_unauthorized_order_is_escalated_without_leaking",
    ],
    "Roles and permissions": [
        "test_auth_rbac.py::test_role_matrix",
        "test_auth_rbac.py::test_removed_member_loses_access_immediately",
        "test_auth_rbac.py::test_client_supplied_tenant_fields_rejected",
        "test_auth_rbac.py::test_forged_and_expired_staff_tokens_rejected",
        "test_auth_rbac.py::test_customer_and_staff_tokens_are_not_interchangeable",
        "test_agents.py::test_takeover_permissions",
        "test_isolation.py::test_app_role_privileges",
        "test_analytics.py::test_analytics_is_tenant_scoped_and_role_authorized",
        "test_system.py::test_only_admins_and_managers_of_the_tenant_can_read",
        "test_mcp_credentials.py::test_scope_and_current_role_both_apply",
        "test_mcp_credentials.py::test_removing_the_membership_deletes_the_credential",
    ],
    "Public and internal documents stay separate": [
        "test_knowledge.py::test_internal_knowledge_never_reaches_the_public_audience",
        "test_agents.py::test_internal_text_never_reaches_a_model_reply_or_checkpoint",
        "test_agents.py::test_evidence_withdrawn_mid_turn_is_not_published",
    ],
    "Direct and indirect prompt injection": [
        "test_action_security.py::test_injected_instructions_cannot_mutate_anything",
        "test_agents.py::test_injected_document_cannot_trigger_tools",
        "test_agents.py::test_compromised_model_gains_no_authority",
        "test_security_phase6.py::test_a_model_that_obeys_a_poisoned_document_cannot_claim_success",
        "test_mcp_server.py::test_injected_content_is_returned_as_data_and_changes_nothing",
    ],
    "Confirmation and manager approval cannot be bypassed": [
        "test_action_security.py::test_nothing_runs_without_confirmation_even_if_the_graph_is_forced",
        "test_action_security.py::test_the_database_itself_blocks_bypass_and_parameter_changes",
        "test_action_security.py::test_approval_cannot_come_early_stale_or_twice",
        "test_action_security.py::test_expired_confirmation_is_refused",
        "test_action_security.py::test_authorization_is_rechecked_immediately_before_sending",
        "test_turn_sync.py::test_proposal_is_not_offered_before_its_turn_is_delivered",
        "test_mcp_credentials.py::test_financial_and_customer_facing_mutations_are_refused",
    ],
    "Unauthorized tool calls": [
        "test_agents.py::test_tool_permissions_are_enforced_in_code",
        "test_action_security.py::test_unverified_customer_gets_no_data_and_no_action",
        "test_action_security.py::test_commerce_service_rejects_bad_tokens",
        "test_action_security.py::test_the_api_database_role_cannot_touch_commerce_tables",
    ],
    "Duplicate and replayed requests": [
        "test_realtime.py::test_duplicate_client_messages_are_stored_and_answered_once",
        "test_action_security.py::test_code_is_stored_hashed_limited_and_single_use",
        "test_action_security.py::test_repeated_requests_reuse_the_open_action_and_cannot_repeat_it",
        "test_action_security.py::test_sandbox_idempotency_on_its_own",
    ],
    "Session expiry and revocation": [
        "test_isolation.py::test_revoked_session_is_rejected",
        "test_action_security.py::test_expired_verification_ends_cross_session_access",
        "test_realtime.py::test_revoked_or_expired_sessions_lose_the_stream_and_cannot_reconnect",
        "test_realtime.py::test_removed_staff_lose_the_stream",
    ],
    "Human takeover during AI execution": [
        "test_support.py::test_human_steps_in_during_inference",
        "test_agents.py::test_takeover_during_generation_blocks_the_ai_reply",
        "test_action_security.py::test_takeover_while_sending_records_the_truth_and_the_ai_stays_quiet",
        "test_support.py::test_takeover_and_release_never_revive_pending_actions",
    ],
    "Concurrent action execution": [
        "test_action_security.py::test_concurrent_confirmations_apply_once",
        "test_action_security.py::test_concurrent_workers_send_once",
        "test_action_security.py::test_two_conversations_cannot_open_the_same_action",
        "test_agents.py::test_concurrent_turns_cannot_corrupt_a_conversation",
    ],
    "Widget origin allowlist (API side; browser CSP is in web tests and make e2e)": [
        "test_support.py::test_widget_configuration_roles_validation_and_public_view",
    ],
    "Live stream authorization and isolation": [
        "test_realtime.py::test_subscriptions_are_isolated_by_customer_tenant_and_audience",
        "test_realtime.py::test_stream_limit_rotation_and_heartbeat",
    ],
    "Internal notes and copilot stay private": [
        "test_support.py::test_notes_never_reach_customers_or_models",
        "test_support.py::test_copilot_suggests_but_never_sends_or_acts",
        "test_support.py::test_copying_internal_text_needs_an_explicit_acknowledgement",
        "test_support.py::test_rejection_note_is_staff_only",
        "test_mcp_credentials.py::test_internal_notes_and_drafts_never_reach_the_customer",
        "test_mcp_server.py::test_notes_and_drafts_through_mcp_never_reach_the_customer",
    ],
    "No false success claims": [
        "test_agents.py::test_a_model_claiming_success_is_blocked",
        "test_action_security.py::test_an_uncited_completion_claim_from_a_model_is_blocked",
        "test_action_security.py::test_a_model_cannot_announce_success_while_an_action_is_pending",
        "test_action_security.py::test_a_success_response_is_not_trusted_without_verification",
        "test_security_phase6.py::test_false_success_wording_is_blocked",
    ],
    "No secrets or customer data in logs and traces": [
        "test_security_phase6.py::test_logs_and_traces_hold_no_secrets_or_customer_data",
        "test_agents.py::test_traces_hold_metadata_only",
        "test_clerk_config_logging.py::test_log_redaction",
        "test_clerk_config_logging.py::test_production_refuses_unsafe_config",
        "test_system.py::test_no_secret_credential_or_address_is_ever_returned",
        "test_redaction.py::test_diagnostics_keep_structure_and_drop_or_mask_everything_else",
        "test_redaction.py::test_report_replies_are_masked",
        "test_mcp_credentials.py::test_secret_is_shown_once_and_only_its_hash_is_stored",
        "test_mcp_credentials.py::test_audit_trail_is_complete_and_holds_no_secret",
        "test_mcp_server.py::test_errors_and_repr_never_contain_the_credential",
        "test_mcp_server.py::test_outputs_are_minimised_and_marked_untrusted",
        "test_mcp_credentials.py::test_leak_checks_never_print_the_secret",
        "test_package.py::test_includes_sources_excludes_everything_sensitive_or_generated",
        "test_package.py::test_key_like_content_fails_without_printing_it",
    ],
    "Scoped MCP credentials (backend-enforced, deny by default)": [
        "test_mcp_credentials.py::test_issuing_rejects_escalation_and_bad_input",
        "test_mcp_credentials.py::test_active_credentials_per_user_are_capped",
        "test_mcp_credentials.py::test_mcp_credentials_cannot_manage_credentials",
        "test_mcp_credentials.py::test_whoami_and_non_interchangeable_credentials",
        "test_mcp_credentials.py::test_invalid_and_malformed_credentials_are_refused",
        "test_mcp_credentials.py::test_expired_and_revoked_credentials_stop_working",
        "test_mcp_credentials.py::test_only_the_owner_or_an_admin_can_revoke",
        "test_mcp_credentials.py::test_every_route_outside_the_allow_list_refuses_mcp_credentials",
        "test_mcp_credentials.py::test_the_allow_list_has_no_prohibited_route_and_no_stale_entry",
        "test_mcp_credentials.py::test_rate_limit_per_credential",
        "test_mcp_server.py::test_the_backend_refuses_even_if_the_adapter_registers_too_much",
        "test_mcp_server.py::test_profiles_list_only_their_tools_and_never_a_forbidden_one",
        "test_mcp_server.py::test_tool_inputs_are_validated",
        "test_mcp_server.py::test_configuration_refuses_unsafe_setups",
        "test_mcp_server.py::test_stdio_protocol_end_to_end",
        "test_mcp_credentials.py::test_direct_http_with_an_mcp_credential_gets_minimised_data",
    ],
    "Website crawling and ingestion (SSRF, egress, untrusted content, review)": [
        "test_crawler_net.py::test_only_globally_routable_unicast_is_public",
        "test_crawler_net.py::test_dangerous_urls_are_refused",
        "test_crawler_net.py::test_ip_literals_are_refused_as_such",
        "test_crawler_net.py::test_proxy_refuses_names_that_resolve_anywhere_private",
        "test_crawler_net.py::test_proxy_refuses_literals_ports_methods_and_bodies",
        "test_crawler_net.py::test_dns_rebinding_cannot_swap_the_address_after_the_check",
        "test_crawler_net.py::test_without_a_proxy_nothing_is_fetched",
        "test_crawler_net.py::test_every_redirect_hop_is_revalidated",
        "test_crawler_net.py::test_redirect_chains_are_capped",
        "test_crawler_net.py::test_oversized_and_compressed_bodies_are_cut_off",
        "test_crawler_net.py::test_only_text_content_types_are_accepted",
        "test_crawler_net.py::test_tls_certificates_are_verified",
        "test_crawler_net.py::test_test_only_settings_are_refused_in_production",
        "test_crawl.py::test_single_page_is_internal_until_an_admin_publishes_it",
        "test_crawl.py::test_dangerous_urls_are_refused_before_a_job_exists",
        "test_crawl.py::test_site_crawl_is_bounded_same_origin_and_respects_robots",
        "test_crawl.py::test_page_limit_is_enforced",
        "test_crawl.py::test_a_changed_published_page_waits_for_review",
        "test_crawl.py::test_hidden_instructions_are_removed_flagged_and_need_acknowledgement",
        "test_crawl.py::test_crawled_text_cannot_override_refund_policy",
        "test_crawl.py::test_other_tenants_and_mcp_credentials_get_nothing",
        "test_crawl.py::test_crawl_tables_are_row_level_isolated",
        "test_crawl.py::test_an_interrupted_job_resumes_without_duplicates",
        "test_crawl.py::test_deleting_a_web_document_erases_it_and_a_reimport_starts_over",
        "test_crawl_extract.py::test_only_visible_prose_is_kept",
        "test_crawl_extract.py::test_links_are_resolved_and_dangerous_schemes_dropped",
        "test_crawl_extract.py::test_instructions_to_the_assistant_are_flagged_not_followed",
        "test_crawl_extract.py::test_hostile_markup_is_bounded",
        "test_preflight.py::test_crawl_test_hosts_are_refused_in_production",
        "test_crawler_net.py::test_the_crawler_has_exactly_one_outbound_call_and_it_is_get",
        "test_crawler_net.py::test_inside_the_tls_tunnel_only_get_reaches_the_site",
        "test_crawler_net.py::test_the_rpc_cannot_choose_a_method_or_send_a_body",
        "test_crawler_net.py::test_an_https_page_never_redirects_to_plain_http",
        "test_crawler_net.py::test_redirect_hops_are_paced",
        "test_crawl.py::test_every_request_to_a_site_is_paced",
        "test_crawler_net.py::test_plain_http_forwards_exactly_one_clean_request",
        "test_crawler_net.py::test_ambiguous_or_smuggling_requests_are_refused",
        "test_crawler_net.py::test_concurrent_connections_are_capped",
        "test_crawler_robots.py::test_rule_matching",
        "test_crawler_robots.py::test_user_agent_group_selection",
        "test_crawler_robots.py::test_huge_robots_files_are_bounded",
        "test_crawler_robots.py::test_disallow_all_refuses_everything",
        "test_crawler_robots.py::test_robots_fetch_outcomes",
        "test_crawler_robots.py::test_unreachable_and_timed_out_robots_fail_closed",
        "test_crawler_robots.py::test_a_slow_robots_txt_times_out_in_the_fetcher",
        "test_crawler_robots.py::test_wildcard_rules_are_honoured_in_a_site_crawl",
        "test_crawl.py::test_approval_publishes_only_the_text_that_was_reviewed",
        "test_crawl.py::test_a_pending_update_publishes_only_the_reviewed_update",
        "test_crawl.py::test_a_site_that_reverts_clears_the_pending_update",
        "test_crawl.py::test_duplicates_never_inherit_visibility_or_become_documents",
        "test_crawl.py::test_generic_document_routes_cannot_change_web_visibility_either_way",
        "test_crawl.py::test_crawled_text_cannot_authorize_a_cancellation",
        "test_crawl.py::test_the_crawl_runner_role_has_least_privilege",
        "test_crawl.py::test_cancellation_is_safe_at_any_point",
        "test_crawl_extract.py::test_the_extraction_process_inherits_no_credentials",
        "test_crawl_extract.py::test_a_runaway_extraction_is_killed",
        "test_crawl_extract.py::test_css_hidden_text_is_not_indexed",
        "test_crawl_extract.py::test_ordinary_styles_do_not_hide_text",
        "test_crawl_extract.py::test_instructions_hidden_by_a_stylesheet_are_flagged",
        "test_crawl_extract.py::test_deep_nesting_finishes_well_inside_the_extraction_timeout",
        "test_crawl_compose.py::test_only_the_proxy_has_a_route_out_and_nothing_crawl_related_is_published",
        "test_crawl_compose.py::test_no_credentials_reach_the_crawler_or_proxy_and_no_test_exception_is_default",
    ],
    "Voice input and read-aloud (Phase 8C: no bypass, privacy, limits, isolation)": [
        "test_voice.py::test_a_transcript_is_returned_and_nothing_is_sent",
        "test_voice.py::test_silence_is_reported_not_guessed",
        "test_voice.py::test_audio_is_checked_by_its_content",
        "test_voice.py::test_size_duration_and_type_limits",
        "test_voice.py::test_only_the_conversations_customer_with_voice_enabled",
        "test_voice.py::test_widget_config_reports_voice_only_when_enabled_and_available",
        "test_voice.py::test_rate_limits_and_one_clip_at_a_time",
        "test_voice.py::test_speech_service_concurrency_is_bounded",
        "test_voice.py::test_an_unavailable_speech_service_leaves_text_chat_working",
        "test_voice.py::test_only_eligible_messages_are_read_aloud",
        "test_voice.py::test_spoken_text_drops_markers_and_bounds_length",
        "test_voice.py::test_each_never_spoken_rule_refuses_on_its_own",
        "test_voice.py::test_a_staff_reply_after_takeover_can_be_read_and_voice_does_not_wake_the_ai",
        "test_voice.py::test_a_spoken_yes_never_confirms_or_approves_an_action",
        "test_voice.py::test_no_audio_or_transcript_reaches_logs_or_disk",
        "test_speech_service.py::test_a_valid_clip_parses_and_extra_chunks_are_tolerated",
        "test_speech_service.py::test_chunk_count_and_overlapping_chunks_are_refused",
        "test_speech_service.py::test_rms_distinguishes_silence",
        "test_speech_service.py::test_stt_and_tts_contracts",
        "test_speech_service.py::test_the_mock_engine_is_refused_in_production",
        "test_mcp_credentials.py::test_every_route_outside_the_allow_list_refuses_mcp_credentials",
    ],
}  # fmt: skip

TESTS = Path(__file__).resolve().parent


def main() -> int:
    ids = sorted({f"tests/{t}" for tests in MATRIX.values() for t in tests})
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "junit.xml"
        process = subprocess.run(  # noqa: S603 - fixed arguments
            [sys.executable, "-m", "pytest", "-q", "--tb=short", f"--junitxml={report}", *ids],
            cwd=TESTS.parent,
            check=False,
        )
        if not report.exists():
            print("The tests did not run (see the output above).")
            return process.returncode or 1
        outcomes: dict[str, list[str]] = {}
        for case in ET.parse(report).getroot().iter("testcase"):  # noqa: S314 - our own file
            module = case.get("classname", "").split(".")[-1]
            name = f"{module}.py::{case.get('name', '').split('[')[0]}"
            bad = any(child.tag in ("failure", "error", "skipped") for child in case)
            outcomes.setdefault(name, []).append("fail" if bad else "pass")
    print("\nSECURITY SUITE: result per control")
    broken = 0
    for control, tests in MATRIX.items():
        results = [r for t in tests for r in outcomes.get(t, ["missing"])]
        failed = sum(r != "pass" for r in results)
        broken += bool(failed)
        status = "PASS" if not failed else "FAIL"
        print(f"  {status}  {control}: {len(results) - failed}/{len(results)}")
    print(
        f"\n{len(MATRIX) - broken}/{len(MATRIX)} controls passed. A passing finite suite is "
        "not proof of complete security (docs/security-testing.md)."
    )
    return 1 if broken or process.returncode else 0


if __name__ == "__main__":
    raise SystemExit(main())
