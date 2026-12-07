# 公开源码发布验证记录

完整离线回归在修改前源码独立快照和当前源码执行。未调用真实付费接口。

feiyu-public-regression: ['Ran 1893 tests in 122.690s', 'FAILED (failures=134, errors=3)']
feiyu-baseline-regression: ['Ran 1909 tests in 110.736s', 'FAILED (failures=150, errors=6)']

新增失败：['ERROR: setUpClass (test_project_settings.ProjectSettingsPageTest)', 'FAIL: test_account_scripts_isolate_corrupt_script_files_without_exposing_them (test_main.TaskEndpointTest)', 'FAIL: test_channels_publish_draft_rejects_blank_description_before_the_workspace_is_changed (test_title.TitleEndpointTest)', 'FAIL: test_completed_task_with_rewrite_warning_keeps_the_editor_available (test_frontend.DownloadPageLayoutTest)', 'FAIL: test_delete_ready_link_script_removes_its_task_directory_and_script_assets (test_main.TaskEndpointTest)', 'FAIL: test_delete_script_endpoint_removes_the_selected_script_and_its_assets (test_main.TaskEndpointTest)', 'FAIL: test_health_reports_real_registry (test_plugin_health.HealthEndpointTest)', 'FAIL: test_health_surfaces_plugin_failure (test_plugin_health.HealthEndpointTest)', 'FAIL: test_interface_view_reports_status_without_leaking_the_key (test_project_settings.ProjectSettingsEndpointTest)', 'FAIL: test_module_drops_its_page_heading (test_frontend.BreakdownHeaderTest)', 'FAIL: test_processing_uses_a_large_single_status_card (test_frontend.DownloadPageLayoutTest)', 'FAIL: test_publish_draft_rejects_an_oversized_topic_before_touching_script_state (test_title.TitleEndpointTest)', 'FAIL: test_publish_multipart_rejects_mime_extension_mismatch (test_main.PublisherApiTest)', 'FAIL: test_publish_stage_omits_redundant_platform_display_buttons (test_frontend.DownloadPageLayoutTest)', 'FAIL: test_radar_suggest_failure_returns_neutral_message (test_upstream_redaction.ApiRedactionTest)', 'FAIL: test_retired_download_endpoint_returns_no_provider_details (test_upstream_redaction.ApiRedactionTest)', 'FAIL: test_retired_key_endpoint_never_reveals_stored_key (test_project_settings.ProjectSettingsEndpointTest)', 'FAIL: test_task_rewrite_endpoint_allows_clearing_a_saved_draft (test_main.TaskEndpointTest)', 'FAIL: test_title_stage_sits_between_split_and_cover_with_dual_platform_publish_draft_controls (test_frontend.DownloadPageLayoutTest)']

完整回归没有全绿。主要失败来自真实网络被离线保护拦截，另有浏览器断言失败。以下列出本次完整回归全部失败/错误名称：

- `ERROR: setUpClass (test_project_settings.ProjectSettingsPageTest)`
- `ERROR: test_breakdown_actions_webkit (unittest.loader._FailedTest)`
- `ERROR: test_publish_previews_browser (unittest.loader._FailedTest)`
- `FAIL: test_a_topic_is_linked_when_its_draft_script_is_created (test_topics.TopicApiTest)`
- `FAIL: test_account_and_blank_script_endpoints_persist_content_and_stage (test_main.TaskEndpointTest)`
- `FAIL: test_account_deletion_endpoints_remove_owned_scripts_assets_and_templates (test_main.TaskEndpointTest)`
- `FAIL: test_account_name_endpoint_renames_only_user_account_name (test_main.TaskEndpointTest)`
- `FAIL: test_account_rewrite_prompt_api_round_trips_multiline_content (test_main.TaskEndpointTest)`
- `FAIL: test_account_scripts_isolate_corrupt_script_files_without_exposing_them (test_main.TaskEndpointTest)`
- `FAIL: test_account_templates_are_created_updated_and_scoped (test_main.CoverTemplateEndpointTest)`
- `FAIL: test_add_blogger_reuses_shared_record (test_monitor.MonitorApiTest)`
- `FAIL: test_add_profile_is_account_scoped_and_cached_profile_is_not_counted_again (test_monitor.MonitorApiTest)`
- `FAIL: test_adding_a_breakdown_to_topics_requires_an_analysis_and_links_back (test_breakdowns.BreakdownApiTest)`
- `FAIL: test_adopts_plugin_media_as_publish_video (test_publish_adopt.PublishAdoptApiTest)`
- `FAIL: test_analyze_requires_a_ready_transcript_and_stores_a_complete_report (test_breakdowns.BreakdownApiTest)`
- `FAIL: test_api_key_settings_endpoints_are_not_exposed (test_main.TaskEndpointTest)`
- `FAIL: test_assets_login_and_fill_reach_manual_review_without_final_publish (test_main.PublisherApiTest)`
- `FAIL: test_blank_script_generation_uses_its_title_without_saved_content (test_title.TitleEndpointTest)`
- `FAIL: test_blank_script_title_endpoint_updates_blank_scripts_and_rejects_links (test_main.TaskEndpointTest)`
- `FAIL: test_blank_script_title_endpoint_validates_trimmed_title_length (test_main.TaskEndpointTest)`
- `FAIL: test_blogger_list_page_size_comes_from_the_panel (test_monitor.MonitorApiTest)`
- `FAIL: test_channels_publish_draft_rejects_blank_description_before_the_workspace_is_changed (test_title.TitleEndpointTest)`
- `FAIL: test_collect_endpoint_does_not_duplicate_a_running_job (test_monitor.MonitorApiTest)`
- `FAIL: test_collect_requires_login (test_monitor.MonitorLoginGuardTest)`
- `FAIL: test_completed_link_workspace_serves_its_split_video_and_timed_transcript (test_main.TaskEndpointTest)`
- `FAIL: test_completed_task_with_rewrite_warning_keeps_the_editor_available (test_frontend.DownloadPageLayoutTest)`
- `FAIL: test_config_endpoint_rejects_unsupported_interval (test_review.ReviewApiTest)`
- `FAIL: test_cover_endpoint_skips_busy_aspects_and_returns_only_the_new_job (test_main.CoverGenerationPersistenceTest)`
- `FAIL: test_cover_state_endpoint_rejects_missing_script (test_main.TaskEndpointTest)`
- `FAIL: test_cover_state_endpoint_roundtrips_and_sanitizes (test_main.TaskEndpointTest)`
- `FAIL: test_cover_title_generation_endpoint_returns_async_result_without_exposing_source_title (test_title.TitleEndpointTest)`
- `FAIL: test_create_breakdown_starts_a_task_without_touching_the_script_list (test_breakdowns.BreakdownApiTest)`
- `FAIL: test_delete_ready_link_script_removes_its_task_directory_and_script_assets (test_main.TaskEndpointTest)`
- `FAIL: test_delete_script_endpoint_removes_the_selected_script_and_its_assets (test_main.TaskEndpointTest)`
- `FAIL: test_delete_script_is_blocked_while_publish_fill_is_active (test_main.TaskEndpointTest)`
- `FAIL: test_downloaded_video_in_its_own_folder_is_served (test_main.TaskEndpointTest)`
- `FAIL: test_downloaded_video_supports_safari_head_probe_and_head_range_probe (test_main.TaskEndpointTest)`
- `FAIL: test_editing_workflow_status_is_labeled_as_pending_shoot (test_frontend.DownloadPageLayoutTest)`
- `FAIL: test_experience_requires_a_note_first (test_review.ReviewApiTest)`
- `FAIL: test_failed_link_script_delete_removes_its_script_and_task_directory (test_main.TaskEndpointTest)`
- `FAIL: test_file_endpoint_serves_supported_poster_images_without_broadening_file_access (test_main.TaskEndpointTest)`
- `FAIL: test_follow_update_and_unfollow_keep_shared_records (test_monitor.MonitorApiTest)`
- `FAIL: test_generate_recommendations_requires_login_when_available (test_monitor.MonitorLoginGuardTest)`
- `FAIL: test_get_breakdown_merges_the_transcript_and_reports_missing_media (test_breakdowns.BreakdownApiTest)`
- `FAIL: test_health_reports_real_registry (test_plugin_health.HealthEndpointTest)`
- `FAIL: test_health_surfaces_plugin_failure (test_plugin_health.HealthEndpointTest)`
- `FAIL: test_home_endpoints_cover_tasks_and_inspirations (test_home.HomeApiTest)`
- `FAIL: test_home_endpoints_reject_invalid_input (test_home.HomeApiTest)`
- `FAIL: test_interface_view_reports_status_without_leaking_the_key (test_project_settings.ProjectSettingsEndpointTest)`
- `FAIL: test_invalid_title_generation_leaves_existing_state_intact (test_title.TitleEndpointTest)`
- `FAIL: test_legacy_creation_endpoints_are_retired_without_network_or_saving (test_project_settings.ProjectSettingsEndpointTest)`
- `FAIL: test_link_script_generates_from_downloaded_title_before_transcription_finishes (test_title.TitleEndpointTest)`
- `FAIL: test_link_script_rejects_title_generation_before_downloaded_metadata_exists (test_title.TitleEndpointTest)`
- `FAIL: test_link_script_rewrite_model_selection_round_trips (test_main.TaskEndpointTest)`
- `FAIL: test_link_script_stage_endpoint_rejects_edit_stage (test_main.TaskEndpointTest)`
- `FAIL: test_logged_out_and_both_authenticated_pages_use_original_today_height (test_trial_gift_browser.TrialGiftBrowserTests)`
- `FAIL: test_manual_covers_save_before_video_and_survive_later_uploads (test_main.PublisherApiTest)`
- `FAIL: test_module_drops_its_page_heading (test_frontend.BreakdownHeaderTest)`
- `FAIL: test_monitor_upstream_failure_returns_neutral_message (test_upstream_redaction.ApiRedactionTest)`
- `FAIL: test_move_script_endpoint_reassigns_the_script_after_publish_safety_check (test_main.TaskEndpointTest)`
- `FAIL: test_move_script_endpoint_rejects_active_publish_and_invalid_target (test_main.TaskEndpointTest)`
- `FAIL: test_note_script_link_experience_and_topic_draft (test_review.ReviewApiTest)`
- `FAIL: test_overlapping_publish_asset_saves_keep_bytes_and_metadata_consistent (test_main.PublisherApiTest)`
- `FAIL: test_overview_and_works_are_scoped_to_the_account (test_monitor.MonitorApiTest)`
- `FAIL: test_overview_returns_options_and_summary (test_review.ReviewApiTest)`
- `FAIL: test_platform_specific_publish_draft_validation_rejects_unknown_platform_and_wrong_fields (test_title.TitleEndpointTest)`
- `FAIL: test_positioning_rejects_overlong_text_and_unknown_accounts (test_project_settings.ProjectSettingsEndpointTest)`
- `FAIL: test_positioning_round_trip_is_scoped_to_one_account (test_project_settings.ProjectSettingsEndpointTest)`
- `FAIL: test_preserves_existing_covers (test_publish_adopt.PublishAdoptApiTest)`
- `FAIL: test_processing_uses_a_large_single_status_card (test_frontend.DownloadPageLayoutTest)`
- `FAIL: test_progressive_identity_and_late_responses (test_subscription_loading_browser.SubscriptionLoadingBrowserTests) (scenario='error')`
- `FAIL: test_progressive_identity_and_late_responses (test_subscription_loading_browser.SubscriptionLoadingBrowserTests) (scenario='orders')`
- `FAIL: test_progressive_identity_and_late_responses (test_subscription_loading_browser.SubscriptionLoadingBrowserTests) (scenario='points')`
- `FAIL: test_publish_asset_save_preserves_concurrent_cover_state_update (test_main.PublisherApiTest)`
- `FAIL: test_publish_asset_status_is_available_for_temporary_messages (test_frontend.DownloadPageLayoutTest)`
- `FAIL: test_publish_assets_accept_multipart_files_then_copy_per_script (test_main.PublisherApiTest)`
- `FAIL: test_publish_assets_get_payload_roundtrips_when_replacing_one_cover (test_main.PublisherApiTest)`
- `FAIL: test_publish_assets_reject_dot_segment_filenames_as_serialized_client_errors (test_main.PublisherApiTest)`
- `FAIL: test_publish_assets_reject_malformed_upload_without_overwriting_saved_assets (test_main.PublisherApiTest)`
- `FAIL: test_publish_assets_replace_saved_covers_with_latest_generated_results (test_main.PublisherApiTest)`
- `FAIL: test_publish_draft_rejects_an_oversized_topic_before_touching_script_state (test_title.TitleEndpointTest)`
- `FAIL: test_publish_fill_requires_assets_and_saved_platform_draft_then_forwards_both (test_main.PublisherApiTest)`
- `FAIL: test_publish_fill_requires_both_existing_owned_covers_on_both_platforms (test_main.PublisherApiTest)`
- `FAIL: test_publish_multipart_rejects_mime_extension_mismatch (test_main.PublisherApiTest)`
- `FAIL: test_publish_multipart_requires_slot_specific_mime_family_and_extension (test_main.PublisherApiTest)`
- `FAIL: test_publish_reconciliation_preserves_manual_cover_and_migrates_legacy_generated_cover (test_main.PublisherApiTest)`
- `FAIL: test_publish_stage_omits_redundant_platform_display_buttons (test_frontend.DownloadPageLayoutTest)`
- `FAIL: test_publish_status_and_login_validate_account_platform_and_strip_private_state (test_main.PublisherApiTest)`
- `FAIL: test_publish_video_multipart_stream_exceeds_legacy_base64_cap (test_main.PublisherApiTest)`
- `FAIL: test_radar_suggest_failure_returns_neutral_message (test_upstream_redaction.ApiRedactionTest)`
- `FAIL: test_recommendation_can_be_dismissed_and_adopted (test_monitor.MonitorApiTest)`
- `FAIL: test_rejects_other_workspace_media_and_missing_account (test_publish_adopt.PublishAdoptApiTest)`
- `FAIL: test_rejects_untrusted_media_references (test_publish_adopt.PublishAdoptApiTest)`
- `FAIL: test_requires_explicit_replace_when_video_exists (test_publish_adopt.PublishAdoptApiTest)`
- `FAIL: test_restore_selected_title_replaces_a_custom_publish_draft (test_title.TitleEndpointTest)`
- `FAIL: test_retired_download_endpoint_returns_no_provider_details (test_upstream_redaction.ApiRedactionTest)`
- `FAIL: test_retired_key_endpoint_never_reveals_stored_key (test_project_settings.ProjectSettingsEndpointTest)`
- `FAIL: test_retired_model_test_does_not_contact_unavailable_provider (test_project_settings.ProjectSettingsEndpointTest)`
- `FAIL: test_retired_model_test_never_verifies_or_saves (test_project_settings.ProjectSettingsEndpointTest)`
- `FAIL: test_retry_reports_a_readable_error_when_the_task_is_not_failed (test_breakdowns.BreakdownApiTest)`
- `FAIL: test_retry_reruns_the_same_task_without_creating_or_reparsing (test_breakdowns.BreakdownApiTest)`
- `FAIL: test_rewrite_prompt_modal_exposes_the_three_persisted_template_choices (test_frontend.DownloadPageLayoutTest)`
- `FAIL: test_root_and_openapi_identify_the_video_script_workbench (test_main.PublicBrandingTest)`
- `FAIL: test_saved_path_reuse_never_snapshots_a_concurrent_partial_overwrite (test_main.PublisherApiTest)`
- `FAIL: test_script_scoped_cover_generation_returns_persisted_recovery_state (test_main.CoverGenerationPersistenceTest)`
- `FAIL: test_settings_endpoint_validates_and_reports_usage (test_monitor.MonitorApiTest)`
- `FAIL: test_slow_publish_asset_save_does_not_stall_health_requests (test_main.PublisherApiTest)`
- `FAIL: test_split_stage_separator_starts_hidden_with_its_optional_button (test_frontend.DownloadPageLayoutTest)`
- `FAIL: test_stage_endpoint_retires_split_and_gates_write_on_a_reference_transcript (test_main.TaskEndpointTest)`
- `FAIL: test_stage_patch_allows_write_only_for_ready_link_scripts (test_writing.WritingEndpointTest)`
- `FAIL: test_structure_edits_persist_without_replacing_content_and_feed_memory (test_writing.WritingEndpointTest)`
- `FAIL: test_task_endpoint_runs_the_pipeline_without_writing_a_script (test_main.TaskEndpointTest)`
- `FAIL: test_task_rewrite_endpoint_allows_clearing_a_saved_draft (test_main.TaskEndpointTest)`
- `FAIL: test_title_endpoints_derive_link_source_persist_state_and_protect_custom_publish_draft (test_title.TitleEndpointTest)`
- `FAIL: test_title_generation_starts_background_job_and_exposes_persisted_progress (test_title.TitleEndpointTest)`
- `FAIL: test_title_settings_endpoint_preserves_quotes_backslashes_equals_and_newlines_exactly (test_title.TitleSettingsTest)`
- `FAIL: test_title_settings_endpoint_round_trips_multiline_prompt_without_exposing_secrets (test_title.TitleSettingsTest)`
- `FAIL: test_title_stage_keeps_source_details_separate_from_both_platform_candidate_groups (test_frontend.DownloadPageLayoutTest)`
- `FAIL: test_title_stage_sits_between_split_and_cover_with_dual_platform_publish_draft_controls (test_frontend.DownloadPageLayoutTest)`
- `FAIL: test_topic_endpoints_cover_the_weekly_planning_flow (test_topics.TopicApiTest)`
- `FAIL: test_topic_endpoints_report_validation_and_missing_records (test_topics.TopicApiTest)`
- `FAIL: test_unknown_account_and_missing_link_are_rejected_before_downloading (test_breakdowns.BreakdownApiTest)`
- `FAIL: test_upload_references_rejects_oversized_image (test_main.CoverReferenceEndpointTest)`
- `FAIL: test_work_saved_state_is_per_account (test_monitor.MonitorApiTest)`
- `FAIL: test_workflow_status_endpoint_updates_a_script_and_rejects_unknown_values (test_main.TaskEndpointTest)`
- `FAIL: test_writing_content_autosaves_and_blank_scripts_are_rejected (test_writing.WritingEndpointTest)`
- `FAIL: test_writing_generate_content_forwards_and_persists_the_anti_similarity_toggle (test_writing.WritingEndpointTest)`
- `FAIL: test_writing_generate_content_uses_structure_profile_and_memory_preferences (test_writing.WritingEndpointTest)`
- `FAIL: test_writing_generate_failure_keeps_existing_structure (test_writing.WritingEndpointTest)`
- `FAIL: test_writing_generate_rejects_a_second_job_while_one_is_running (test_writing.WritingEndpointTest)`
- `FAIL: test_writing_generate_rejects_blank_prompt_and_blank_scripts (test_writing.WritingEndpointTest)`
- `FAIL: test_writing_generate_requires_an_existing_structure_for_content (test_writing.WritingEndpointTest)`
- `FAIL: test_writing_generate_structure_persists_result_prompt_and_memory_injection (test_writing.WritingEndpointTest)`
- `FAIL: test_writing_memory_requires_explicit_rule_and_rejects_empty_node (test_writing.WritingEndpointTest)`
- `FAIL: test_writing_prompt_saves_per_account_node_without_generating (test_writing.WritingEndpointTest)`
- `FAIL: test_writing_state_exposes_state_source_prompts_profile_and_memory (test_writing.WritingEndpointTest)`
- `FAIL: test_writing_state_reports_transcript_not_ready_without_a_transcript (test_writing.WritingEndpointTest)`

Windows 实机安装未验证；macOS 安装入口使用隔离替身验证依赖安装顺序和首次配置及覆盖保护，不代表全新系统安装验证。

## 固定外部版本源后的对比

临时测试启动器仅替换 app.updates.fetch_feed 为无更新的离线返回；业务测试保持原样，修改前在独立归档目录执行。

current: ['Ran 1923 tests in 128.925s', 'FAILED (failures=4, errors=2)']
baseline: ['Ran 1909 tests in 111.664s', 'FAILED (failures=5, errors=6)']

当前独有失败：[]

当前剩余失败：
- `ERROR: test_breakdown_actions_webkit (unittest.loader._FailedTest)`
- `ERROR: test_publish_previews_browser (unittest.loader._FailedTest)`
- `FAIL: test_logged_out_and_both_authenticated_pages_use_original_today_height (test_trial_gift_browser.TrialGiftBrowserTests)`
- `FAIL: test_progressive_identity_and_late_responses (test_subscription_loading_browser.SubscriptionLoadingBrowserTests) (scenario='error')`
- `FAIL: test_progressive_identity_and_late_responses (test_subscription_loading_browser.SubscriptionLoadingBrowserTests) (scenario='orders')`
- `FAIL: test_progressive_identity_and_late_responses (test_subscription_loading_browser.SubscriptionLoadingBrowserTests) (scenario='points')`

导出快照已独立启动：主页、健康、版本状态接口正常；51 个首页静态资源请求均 200。定向发布/版本/安装/重启测试 59 项通过，随后扫描优化的发布专项 13 项再次通过。官网 Python 44 项、前端 21 项通过。

最终发布专项增加两项异常恢复测试：目录替换中断、官网候选写入中断；15 项全部通过。公开提交创建前持久化恢复记录，推送固定 SHA 与 Tag 对象，拒绝带历史目录和偏离准备结果的 main。
