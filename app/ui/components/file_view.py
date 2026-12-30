from pathlib import Path
from functools import partial

from nicegui import ui

from app.core.i18n import _
from app.ui.components.button import custom_button
from app.ui.components.directory_page import PAGE_SIZES
from app.ui.components.file_controls import FileControls
from app.ui.components.separator import breadcrumb_separator


def mount(controller, initial_path):
    columns = [
        {
            "name": "name",
            "label": _("Name"),
            "field": "name",
            "align": "left",
            "required": True,
        },
        {
            "name": "type",
            "label": _("Type"),
            "field": "type",
            "classes": "hidden",
            "headerClasses": "hidden",
        },
        {
            "name": "extension",
            "label": _("Extension"),
            "field": "extension",
            "classes": "sd-extension",
            "headerClasses": "sd-extension",
            "align": "left",
            "style": "width: 0px",
        },
        {
            "name": "size",
            "classes": "sd-size",
            "headerClasses": "sd-size",
            "label": _("Size"),
            "field": "size",
            "required": True,
            "align": "right",
            "style": "width: 0px",
        },
        {
            "name": "created_at",
            "label": _("Created At"),
            "classes": "hidden",
            "headerClasses": "hidden",
            "field": "created_at",
            "style": "width: 0px",
        },
        {
            "name": "updated_at",
            "classes": "sd-updated_at",
            "headerClasses": "sd-updated_at",
            "label": _("Updated At"),
            "field": "updated_at",
            "style": "width: 0px",
        },
        controller.action_column,
    ]

    if controller.is_select_mode:
        columns.remove(controller.action_column)

    controller.browser_table = (
        ui.table(
            columns=columns,
            rows=[],
            row_key="raw_name",
            pagination=0,
            column_defaults={
                "sortable": True,
                "align": "center",
            },
        )
        .classes("sd-files w-full relative-position")
        .props("flat")
    )

    # The default progress row lives in the header, hidden in grid and narrow views.
    with controller.browser_table.add_slot("loading"):
        ui.linear_progress(show_value=False).props("indeterminate").classes(
            "absolute-top"
        )

    controller.browser_table.props["rows-per-page-options"] = list(PAGE_SIZES)
    controller.browser_table.on(
        "request",
        controller.request_page,
        js_handler="event => emit(event.pagination)",
    )
    controller.browser_table.on_select(controller.validate_selection)

    no_matches = _("No items match the filters. Reset filters to show all items.")
    empty = _("No files found.")
    with controller.browser_table.add_slot("no-data"):
        with ui.column().classes("sd-empty w-full items-center"):
            ui.icon("folder_open", size="42px")
            ui.label().bind_text_from(
                controller,
                "directory_rows",
                lambda value: controller.listing_error
                or (no_matches if value or controller.cursor else empty),
            ).classes("font-bold")

            ui.button(_("Reset filters"), on_click=controller.reset_filters).props(
                "flat no-caps"
            ).bind_visibility_from(
                controller,
                "directory_rows",
                lambda value: bool(value or controller.cursor),
            )

    controller.browser_table.props["rows-per-page-label"] = _("Rows per page")
    with controller.browser_table.add_slot("top"):
        render_toolbar(controller, Path(initial_path))

    controller.browser_table.add_slot(
        "body-cell-action",
        f"""
        <q-td :props="props">
            <q-btn v-if="props.row.type === 'file'" icon="visibility" aria-label="{_("Preview file")}" @click.stop="$parent.$emit('preview', {{path: props.row.path}})" @dblclick.stop @keydown.stop @keyup.stop class="text-primary" flat dense><q-tooltip>{_("Preview file")}</q-tooltip></q-btn>
            <q-btn class="sd-more" icon="more_horiz" aria-label="{_("More actions")}" aria-haspopup="true" @dblclick.stop flat dense><q-tooltip>{_("More actions")}</q-tooltip></q-btn>
        </q-td>
    """,
    )

    controller.browser_table.add_slot(
        "body-cell-name",
        """
        <q-td :props="props" class="sd-name">
          <div class="sd-entry" :data-path="props.row.path" :data-name="props.row.raw_name" :data-type="props.row.type">
            <img v-if="props.row.icon === 'image'" alt="" class="sd-thumb" :key="props.row.path" />
            <q-icon :name="props.row.icon" :color="props.row.icon_color" size="24px" />
            <div class="sd-entry-text">
              <button v-if="props.row.type === 'dir' && props.cols.some(c => c.name === 'action')"
                      type="button" @click.stop="$parent.$emit('folder', {name: props.row.raw_name})"
                      @dblclick.stop @keydown.stop @keyup.stop><b>{{ props.row.raw_name }}</b></button>
              <b v-else :title="props.row.raw_name" dir="auto">{{ props.row.raw_name }}</b>
              <small><span v-if="props.row.type === 'file'">{{ props.row.size }}</span>{{ props.row.updated_at }}</small>
            </div>
          </div>
        </q-td>
        """,
    )

    controller.controls = FileControls(
        controller.browser_table, controller.handle_command
    )
    controller.controls.on("thumbnail", controller.load_thumbnail)
    controller.controls.on("navigate", controller.navigate_sidebar)
    controller.controls.on("tree", controller.handle_tree)
    controller.controls.props["quota"] = controller.quota_label()
    controller.browser_table.on("row-dblclick", controller.handle_row_double_click)

    controller.browser_table.on("folder", controller.handle_folder_click)
    controller.browser_table.on("preview", controller.handle_preview_button_click)

    with controller.footer_container:
        with ui.row().classes("items-center gap-2"):
            for key, label in (
                ("↑ ↓", _("Move Selection")),
                ("Space", _("Quick Look")),
                ("F2", _("Rename")),
                ("/", _("Search")),
            ):
                ui.element("kbd").add_slot("default", key)
                ui.label(label)


def render_path(controller, initial_path: Path):
    if not controller.current_path.parts:
        ui.label(_("My files")).classes("sd-title")
        return
    custom_button(
        icon="arrow_upward",
        on_click=controller.back_func,
        tooltip=_("Back to parent directory"),
    ).props["aria-label"] = _("Back to parent directory")
    custom_button(
        text=_("Home"),
        on_click=lambda: controller.goto_func(Path(initial_path)),
        tooltip=_("Navigate to home directory"),
    )
    breadcrumb_separator()

    # Breadcrumb navigation - build cumulative path
    MAX_DISPLAY_PARTS = 3
    path_parts = [p for p in controller.current_path.parts if p]
    cumulative_path = Path()

    for index, p in enumerate(path_parts):

        cumulative_path /= p

        target_path = cumulative_path

        is_first = index == 0
        is_second_last = index == len(path_parts) - 2
        is_last = index == len(path_parts) - 1

        should_display_button = (
            len(path_parts) <= MAX_DISPLAY_PARTS
            or is_first
            or is_second_last
            or is_last
        )

        if should_display_button:
            # Navigation button itself
            if not is_last:
                custom_button(
                    text=p,
                    on_click=lambda path_to_go=target_path: controller.goto_func(
                        path_to_go
                    ),
                )
                breadcrumb_separator()
            else:
                custom_button(
                    text=p,
                    on_click=controller.copy_path_clipboard,
                    tooltip=str(controller.current_path),
                )

        elif index == 1 and len(path_parts) > MAX_DISPLAY_PARTS:
            controller.render_ancestor_menu()
            breadcrumb_separator()


def render_toolbar(controller, initial_path: Path):
    table = controller.browser_table
    with ui.column().classes("sd-toolbar w-full"):
        with ui.row().classes("sd-toolbar-line"):
            nav = ui.button(icon="menu").props("flat round").classes("sd-nav-toggle")
            nav.props["aria-label"] = _("Toggle sidebar")
            nav.tooltip(_("Toggle sidebar"))
            with ui.row().classes("sd-path") as controller.path_bar:
                render_path(controller, initial_path)
            with ui.row().classes("sd-actions"):
                controller.new_directory_button = (
                    ui.button(
                        _("New Directory"),
                        icon="create_new_folder",
                        on_click=controller.handle_new_directory_button_click,
                    )
                    .props("flat no-caps")
                    .classes("sd-new")
                )
                controller.upload_button = (
                    ui.button(
                        _("Upload"),
                        icon="cloud_upload",
                        on_click=controller.handle_upload_button_click,
                    )
                    .props("unelevated no-caps")
                    .classes("sd-upload-trigger")
                )
                with (
                    ui.row()
                    .classes("sd-batch")
                    .bind_visibility_from(controller, "is_select_mode")
                ):
                    selected = _("Selected: {count}")
                    ui.label().bind_text_from(
                        table,
                        "selected",
                        lambda rows: selected.format(count=len(rows)),
                    ).props('role="status"')
                    ui.button(_("Select page"), on_click=controller.select_page).props(
                        "flat no-caps"
                    )
                    ui.button(
                        _("Clear selection"), on_click=controller.clear_selection
                    ).props("flat no-caps")
                    for text, icon, callback, color in [
                        (
                            _("Download"),
                            "cloud_download",
                            controller.handle_download_button_click,
                            "primary",
                        ),
                        (
                            _("Move"),
                            "drive_file_move",
                            controller.handle_move_button_click,
                            "primary",
                        ),
                        (
                            _("Delete"),
                            "delete_outline",
                            controller.handle_delete_button_click,
                            "negative",
                        ),
                    ]:
                        ui.button(
                            text, icon=icon, on_click=callback, color=color
                        ).props("flat no-caps").bind_enabled_from(
                            table, "selected", bool
                        )
        with ui.row().classes("sd-toolbar-line"):
            controller.search_input = (
                ui.input(
                    _("This folder"),
                    value=controller.name_filter,
                    on_change=controller.handle_name_filter_change,
                )
                .props("outlined clearable dense debounce=180")
                .classes("sd-name-filter")
            )
            with controller.search_input.add_slot("prepend"):
                ui.icon("search")
            with controller.search_input.add_slot("append"):
                with ui.button(icon="expand_more").props("flat dense round") as scope:
                    scope.props["aria-label"] = _("Search scope")
                    scope.tooltip(_("Search scope"))
                    with ui.menu():
                        ui.menu_item(
                            _("This folder"),
                            on_click=lambda: controller.search_input.run_method(
                                "focus"
                            ),
                        )
                        ui.menu_item(
                            _("Include subfolders"),
                            on_click=controller.handle_search_button_click,
                        )
                        ui.menu_item(_("All my files"), on_click=controller.search_all)

            controller.filter_button = ui.button(
                _("Filters"), icon="tune", on_click=controller.toggle_filters
            ).props("flat no-caps")
            match_label = _("Matching items")
            controller.count_label = (
                ui.label().classes("sd-count").props('role="status"')
            )
            controller.count_label.props["aria-label"] = match_label
            controller.count_label.tooltip(match_label)
            with ui.row().classes("sd-tools"):
                with (
                    ui.button(icon="sort")
                    .props("flat round")
                    .classes("sd-sort") as sort
                ):
                    sort.props["aria-label"] = _("Sort")
                    sort.tooltip(_("Sort"))
                    with ui.menu():
                        for key, title in [
                            ("name", _("Name")),
                            ("size", _("Size")),
                            ("updated_at", _("Updated At")),
                            ("extension", _("Extension")),
                        ]:
                            ui.menu_item(
                                title, on_click=partial(controller.sort_by, key)
                            )
                view = (
                    ui.button(icon="grid_view")
                    .props("flat round")
                    .classes("sd-view-toggle")
                )
                view.props["aria-label"] = _("Grid view")
                refresh = ui.button(icon="refresh", on_click=controller.refresh).props(
                    "flat round"
                )
                refresh.props["aria-label"] = _("Refresh")
                refresh.tooltip(_("Refresh"))
                controller.edit_button = ui.button(
                    on_click=controller.handle_edit_button_click
                ).props("flat no-caps")
        with ui.grid().classes("sd-filters w-full") as controller.filter_panel:
            controller.type_filter_input = ui.select(
                {
                    "all": _("All items"),
                    "file": _("Files only"),
                    "dir": _("Folders only"),
                },
                value=controller.type_filter,
                label=_("Entry type"),
                on_change=controller.handle_type_filter_change,
            ).props("outlined dense")
            controller.minimum_size_input = ui.input(
                _("Minimum size (MiB)"),
                value=controller.minimum_size_text,
                on_change=controller.handle_size_filter_change,
            ).props("outlined clearable dense inputmode=decimal")
            controller.maximum_size_input = ui.input(
                _("Maximum size (MiB)"),
                value=controller.maximum_size_text,
                on_change=controller.handle_size_filter_change,
            ).props("outlined clearable dense inputmode=decimal")
            controller.start_date_input = ui.input(
                _("Updated on or after (YYYY-MM-DD)"),
                value=controller.start_date_text,
                on_change=controller.handle_date_filter_change,
            ).props("outlined clearable dense")
            controller.end_date_input = ui.input(
                _("Updated on or before (YYYY-MM-DD)"),
                value=controller.end_date_text,
                on_change=controller.handle_date_filter_change,
            ).props("outlined clearable dense")
            ui.button(
                _("Reset filters"),
                icon="restart_alt",
                on_click=controller.reset_filters,
            ).props("flat no-caps")
            controller.validate_size_inputs()
            controller.validate_date_inputs()
        controller.update_filter_panel()
        controller.update_selection_mode()
