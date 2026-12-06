"""Event ids of event rule links (GBRLINK EventID) by event name, for reports, applications and tables.

Report and table events are used by the report and table generators; the application tables are shared with
the application generator and with describe().
"""
from __future__ import annotations

# Report (RDA) section events. 65535 = variable declarations (report level without FormOrSectionID).
REPORT_EVENTS = {
    "refresh": 10, "initialize": 11, "advance": 12, "do_section": 13, "suspend": 14, "end_section": 15,
    "initialize_page_header": 17, "initialize_page_footer": 18, "initialize_report_header": 19,
    "initialize_report_footer": 20, "end_page_header": 21, "end_report_header": 23, "end_report_footer": 24,
    "init_break": 33, "end_break": 34, "init_level_break_footer": 35, "end_level_break_footer": 36,
    "init_level_break_header": 37, "end_level_break_header": 38, "after_last_object": 40,
    "before_level_break": 41}
# events that belong to one section type only
REPORT_EVENT_OWNER = {
    "initialize_page_header": "PAGE_HEADER", "end_page_header": "PAGE_HEADER",
    "initialize_page_footer": "PAGE_FOOTER", "initialize_report_header": "REPORT_HEADER",
    "end_report_header": "REPORT_HEADER", "initialize_report_footer": "REPORT_FOOTER",
    "end_report_footer": "REPORT_FOOTER"}
VARIABLES_EVENT = 65535

# Table event rules (GBRLINK ProductType TER): the events the database layer calls
TABLE_EVENTS = {"delete_before": 1, "insert_before": 3, "update_before": 4, "delete_after": 5, "fetch_after": 6,
                "insert_after": 7, "update_after": 8}

# Application (FDA) form events
FORM_EVENTS = {
    "dialog_is_initialized": 272, "post_dialog_is_initialized": 1536, "grid_record_is_fetched": 1537,
    "write_grid_line_before": 1540, "write_grid_line_after": 1567, "last_grid_record_has_been_read": 1541,
    "end_dialog": 1562, "clear_screen_before_add": 1076,
    "add_rec_to_db_before": 1551, "add_rec_to_db_after": 1552, "update_rec_to_db_before": 1553,
    "update_rec_to_db_after": 1554, "delete_rec_verify_before": 1555, "delete_rec_verify_after": 1556,
    "delete_rec_from_db_before": 1557, "delete_rec_from_db_after": 1558,
    "notified_by_child": 1593, "notified_by_parent": 1597,
    "clear_screen_after_add": 1568, "media_object_header": 1574, "media_object_detail": 1575,
    "subform_is_entered": 1594, "subform_is_exited": 1595}
# Application control events by control kind
CONTROL_EVENTS = {
    "HC": {"button_clicked": 0, "post_button_clicked": 1563},
    "PB": {"button_clicked": 0, "post_button_clicked": 1563},
    "FC": {"control_is_entered": 256, "control_exited_changed_asynch": 512, "control_is_exited": 1570,
           "control_exited_changed_inline": 1571, "visual_assist_button_clicked": 1578,
           "post_visual_assist_button_clicked": 1579},
    "GC": {"col_is_exited": 9869, "col_exited_changed_inline": 9871, "col_exited_changed_asynch": 9896,
           "visual_assist_button_clicked": 9863, "post_visual_assist_button_clicked": 9862,
           "column_clicked": 9860, "selection_changed": 1608, "cell_display_changed": 9856},
    "TP": {"tab_page_is_selected": 9849, "tab_page_is_initialized": 9850, "tab_page_is_unselected": 9848},
    "Grid": {"row_is_entered": 1582, "row_is_exited": 9880, "row_exit_changed_inline": 9870,
             "row_exit_changed_asynch": 9895, "double_click_on_row_header": 1564, "set_focus_on_grid": 1565,
             "kill_focus_on_grid": 1566, "row_is_selected": 1596, "row_is_unselected": 1610,
             "get_custom_grid_row": 1584,
             "add_grid_rec_to_db_before": 1542, "add_grid_rec_to_db_after": 1543, "all_grid_recs_added": 1544,
             "update_grid_rec_to_db_before": 1545, "update_grid_rec_to_db_after": 1546,
             "all_grid_recs_updated": 1547, "delete_grid_rec_verify_before": 1548,
             "delete_grid_rec_verify_after": 1549, "delete_grid_rec_from_db_before": 1550,
             "delete_grid_rec_from_db_after": 1559, "all_grid_recs_deleted": 1560, "add_last_entry_row": 1561}}
# parent/child (tree) control events
TREE_EVENTS = {"tree_node_is_expanding": 9797, "tree_node_selection_change": 9798, "tree_node_is_deleted": 9799,
               "tree_node_is_collapsing": 9796, "set_focus_on_tree": 9795, "tree_begin_drag": 9792,
               "tree_end_drag_drop": 9791, "tree_cancel_drag_drop": 9790, "tree_drag_over_node": 9789,
               "tree_node_level_changed": 9787, "double_click_on_leaf_node": 1564, "get_custom_tree_node": 1584}
TOGGLE_EVENTS = {"button_clicked": 0}
COMBO_EVENTS = {"selection_changed": 0}
# FDA control record tags -> CONTROL_EVENTS kind
CONTROL_KIND = {"FDAHyperButtonControl": "HC", "FDAPushButtonControl": "PB", "FDAEditControl": "FC",
                "FDAColumn": "GC", "FDAGridControl": "Grid", "FDATabPage": "TP"}


def names(table: dict) -> dict[str, str]:
    """{str(event id): name} of an event table."""
    return {str(v): k for k, v in table.items()}
