"""Workspace overview tab for ImGui UI."""

from __future__ import annotations

from typing import Optional

from imgui_bundle import ImVec2, imgui

from .. import i18n
from ..models import WorkspaceData
from .theme import copy_text


class ImGuiOverviewTab:
    def __init__(self, app) -> None:
        self.app = app
        self.workspace: Optional[WorkspaceData] = None
        self.env_name = ""

    def set_workspace(self, workspace: Optional[WorkspaceData], env_name: str) -> None:
        self.workspace = workspace
        self.env_name = env_name

    def render(self) -> None:
        c = self.app.theme.colors
        ws = self.workspace

        # Header
        imgui.text_unformatted(i18n.t("Workspace Overview"))
        imgui.same_line()
        ws_title = (ws.name or ws.root.name) if ws else i18n.t("No environment")
        imgui.text_colored(c["muted"], ws_title)
        imgui.separator()
        imgui.spacing()

        # Workspace info card (auto-resizes to exact content height, never scrolls)
        no_scroll = imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse
        if imgui.begin_child(
            "##overview_card",
            ImVec2(0, 0),
            imgui.ChildFlags_.borders | imgui.ChildFlags_.auto_resize_y,
            no_scroll,
        ):
            imgui.text_colored(c["muted"], i18n.t("Workspace"))
            imgui.separator()

            if ws is None:
                manifest_text = "—"
                root_text = "—"
                plat_text = "—"
                pixi_text = "—"
                lock_text = "—"
            else:
                manifest_text = str(ws.manifest)
                root_text = str(ws.root)
                plat_text = ws.platform or "—"
                pixi_text = ws.pixi_version or "—"
                if not ws.lock_exists:
                    lock_text = i18n.t("Missing (not installed/locked)")
                elif ws.lock_is_stale():
                    lock_text = i18n.t("Manifest is newer than pixi.lock (relock recommended)")
                elif ws.lock_is_unknown():
                    lock_text = i18n.t("Lock file exists (freshness could not be verified)")
                else:
                    lock_text = str(ws.lock_path)

            if imgui.begin_table("##ws_info_tbl", 3, imgui.TableFlags_.sizing_stretch_prop):
                imgui.table_setup_column("k", imgui.TableColumnFlags_.width_fixed, 110.0)
                imgui.table_setup_column("v", imgui.TableColumnFlags_.width_stretch)
                imgui.table_setup_column("act", imgui.TableColumnFlags_.width_fixed, 70.0)

                rows = [
                    ("Manifest", manifest_text, True),
                    ("Directory", root_text, True),
                    ("Platform", plat_text, False),
                    ("Pixi", pixi_text, False),
                    ("Lock file", lock_text, False),
                ]
                for idx, (label, val, can_copy) in enumerate(rows):
                    imgui.table_next_row()
                    imgui.table_set_column_index(0)
                    imgui.text_colored(c["muted"], i18n.t(label))
                    imgui.table_set_column_index(1)
                    imgui.text_unformatted(val)
                    imgui.table_set_column_index(2)
                    if can_copy and val != "—":
                        if imgui.small_button(f"{i18n.t('Copy')}##ov_cp_{idx}"):
                            copy_text(val)
                imgui.end_table()

            imgui.spacing()
            imgui.begin_disabled(ws is None)
            no_links_val = bool(ws.no_links) if ws else False
            changed, new_no_links = imgui.checkbox(
                i18n.t("No file links for all environments in this workspace"),
                no_links_val,
            )
            if changed and ws is not None:
                self.app.set_workspace_no_links(new_no_links)
            imgui.text_colored(
                c["muted"],
                i18n.t(
                    "Stores .pixi-env-manager.json next to pixi.toml. Existing environments require reinstall to replace existing links."
                ),
            )

            imgui.spacing()
            with self.app.theme.accent_button():
                if imgui.button(i18n.t("Install / Update")):
                    self.app.install_env()
            imgui.same_line()
            if imgui.button(i18n.t("Relock")):
                self.app.lock_env()
            imgui.same_line()
            if imgui.button(i18n.t("Clean Environment…")):
                self.app.clean_env()
            imgui.same_line()
            if imgui.button(i18n.t("Open Folder")):
                self.app.open_workspace_folder()
            imgui.end_disabled()
        imgui.end_child()

        # Warnings banner
        if ws is not None:
            warnings = []
            current = ws.get_env(self.env_name)
            if current and not current.installed:
                warnings.append(
                    i18n.t("The current environment is not installed; packages and run functions may be unavailable.")
                )
            if not ws.lock_exists:
                warnings.append(i18n.t("No pixi.lock yet. Run Install / Update first."))
            elif ws.lock_is_stale():
                warnings.append(i18n.t("pixi.lock is stale; relock the environment."))
            elif ws.lock_is_unknown():
                warnings.append(
                    i18n.t("Could not verify whether pixi.lock is current; relocking is recommended.")
                )
            pkg_err = ws.package_errors.get(self.env_name)
            if pkg_err:
                warnings.append(i18n.t("Failed to read packages: ") + pkg_err.splitlines()[0])
            if ws.task_error:
                warnings.append(i18n.t("Failed to read tasks: ") + ws.task_error.splitlines()[0])
            if warnings:
                imgui.spacing()
                imgui.push_text_wrap_pos(0.0)
                imgui.text_colored(c["warning"], "  ".join("[!] " + w for w in warnings))
                imgui.pop_text_wrap_pos()

        # Environments table
        imgui.spacing()
        imgui.text_unformatted(i18n.t("Environments"))
        avail_h = max(100.0, imgui.get_content_region_avail().y - 26.0)
        table_flags = (
            imgui.TableFlags_.borders
            | imgui.TableFlags_.row_bg
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.scroll_y
            | imgui.TableFlags_.sizing_stretch_prop
        )
        if imgui.begin_table("##overview_envs", 4, table_flags, ImVec2(0, avail_h)):
            imgui.table_setup_scroll_freeze(0, 1)
            imgui.table_setup_column(i18n.t("Environment"), imgui.TableColumnFlags_.width_fixed, 130.0)
            imgui.table_setup_column(i18n.t("Feature"), imgui.TableColumnFlags_.width_fixed, 180.0)
            imgui.table_setup_column(i18n.t("Dependency count"), imgui.TableColumnFlags_.width_fixed, 110.0)
            imgui.table_setup_column(i18n.t("Environment path"), imgui.TableColumnFlags_.width_stretch)
            imgui.table_headers_row()

            if ws is not None:
                for env in ws.envs:
                    imgui.table_next_row()
                    imgui.table_set_column_index(0)
                    selected = env.name == self.env_name
                    clicked, _ = imgui.selectable(
                        f"{env.name}##env_row_{env.name}",
                        selected,
                        imgui.SelectableFlags_.span_all_columns | imgui.SelectableFlags_.allow_double_click,
                    )
                    if clicked and imgui.is_mouse_double_clicked(0):
                        self.app.set_environment(env.name)
                    if imgui.begin_popup_context_item(f"##env_ctx_{env.name}"):
                        if imgui.menu_item_simple(i18n.t("Switch to this environment")):
                            self.app.set_environment(env.name)
                        if imgui.menu_item_simple(i18n.t("Copy Environment Path")):
                            copy_text(env.prefix or "")
                        imgui.end_popup()

                    imgui.table_set_column_index(1)
                    imgui.text_unformatted(", ".join(env.features))
                    imgui.table_set_column_index(2)
                    imgui.text_unformatted(str(len(env.dependencies) + len(env.pypi_dependencies)))
                    imgui.table_set_column_index(3)
                    imgui.text_unformatted(env.prefix or i18n.t("(not installed)"))
            imgui.end_table()

        # Stats line
        if ws is not None:
            packages = ws.packages_for_env(self.env_name)
            explicit = sum(1 for p in packages if p.is_explicit)
            tasks = ws.tasks_for_env(self.env_name)
            stats = i18n.translate_dynamic(
                "Environment: {}  ·  {} package(s) installed ({} explicit)  ·  {} task(s)  ·  {} environment(s)".format(
                    self.env_name or "—",
                    len(packages),
                    explicit,
                    len(tasks),
                    len(ws.envs),
                )
            )
            imgui.text_colored(c["muted"], stats)
