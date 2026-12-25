"""Installed packages browser, filtering, sorting, and update discovery for ImGui UI."""

from __future__ import annotations

from functools import cmp_to_key
from pathlib import Path
from typing import Dict, List, Optional

from imgui_bundle import ImVec2, imgui

from .. import i18n
from ..local_packages import resolve_manifest_local_path, scan_site_packages_local
from ..manifest import normalize_package_name
from ..models import Package, WorkspaceData
from ..util import format_size, shorten_path, truncate_text
from ..versions import compare_versions
from .theme import copy_text


class ImGuiLibrariesTab:
    def __init__(self, app) -> None:
        self.app = app
        self.workspace: Optional[WorkspaceData] = None
        self.env_name = ""
        self.base_mode = False
        self.packages: List[Package] = []
        self._by_key: Dict[str, Package] = {}
        self._workspace_token = 0

        self.filter_scope = "user"  # "user" | "all"
        self.search_text = ""
        self.kind_filter = 0  # 0=All, 1=Conda, 2=PyPI
        self.sort_column = "name"
        self.sort_reverse = False
        self.selected_key: Optional[str] = None
        self.loading_text = ""
        self.checking_compat = False

        self._filtered_cache: List[Package] = []
        self._cache_dirty = True

    @staticmethod
    def _pkg_key(pkg: Package) -> str:
        return f"{pkg.kind}:{normalize_package_name(pkg.name)}:{pkg.name}"

    def set_workspace(
        self,
        workspace: Optional[WorkspaceData],
        env_name: str,
        base_mode: bool = False,
    ) -> None:
        self._workspace_token += 1
        self.workspace = workspace
        self.env_name = env_name
        self.base_mode = base_mode
        if base_mode and self.filter_scope == "user":
            self.filter_scope = "all"
        self.loading_text = ""
        if workspace is None:
            self.packages = []
        elif base_mode:
            self.packages = self._base_packages(workspace)
            self._enrich_local_packages(workspace, "default")
        else:
            self.packages = list(workspace.packages_for_env(env_name))
            for pkg in self.packages:
                pkg.name = workspace.scopes.declared_name_for(pkg.name)
                pkg.scope = workspace.scopes.scope_for(pkg.name)
            self._enrich_local_packages(workspace, env_name)
        self._by_key = {self._pkg_key(p): p for p in self.packages}
        if self.selected_key not in self._by_key:
            self.selected_key = self._pkg_key(self.packages[0]) if self.packages else None
        self._cache_dirty = True

    def _enrich_local_packages(self, workspace: WorkspaceData, env_name: str) -> None:
        """Annotate packages with local/editable paths from manifest and site-packages."""
        env_info = workspace.get_env(env_name)
        prefix = env_info.prefix if env_info else ""
        site_locals = scan_site_packages_local(prefix)
        by_norm: Dict[str, Package] = {}

        for pkg in self.packages:
            norm = normalize_package_name(pkg.name)
            by_norm[norm] = pkg
            # Reset local fields before annotating
            pkg.local_path = ""
            pkg.is_editable = False
            pkg.local_managed = False

            manifest_local = workspace.scopes.local_spec_for(pkg.name)
            if manifest_local is not None:
                scope, spec = manifest_local
                pkg.scope = scope
                pkg.local_path = resolve_manifest_local_path(workspace.manifest, spec.local_path)
                pkg.is_editable = spec.editable
                pkg.local_managed = True
                pkg.is_explicit = True
                pkg.requested_spec = "editable" if spec.editable else "path"

            if norm in site_locals:
                sl = site_locals[norm]
                if not pkg.local_path:
                    pkg.local_path = str(sl.get("local_path") or "")
                if sl.get("editable"):
                    pkg.is_editable = True
                pkg.is_explicit = True

        # Include manifest-declared local packages not yet in pixi list
        for scope, spec in workspace.scopes.all_local_specs():
            norm = normalize_package_name(spec.name)
            if norm in by_norm:
                continue
            resolved = resolve_manifest_local_path(workspace.manifest, spec.local_path)
            sl = site_locals.get(norm)
            pkg = Package(
                name=spec.name,
                version=str(sl.get("version") or "—") if sl else "—",
                kind=spec.kind,
                source=resolved,
                is_explicit=True,
                requested_spec=spec.spec,
                scope=scope,
                installed=sl is not None,
                local_path=resolved,
                is_editable=spec.editable,
                local_managed=True,
            )
            self.packages.append(pkg)
            by_norm[norm] = pkg

        # Include unmanaged editable/local installs detected in site-packages (e.g. legacy pip -e)
        if not self.base_mode:
            for norm, sl in site_locals.items():
                if norm in by_norm:
                    continue
                pkg = Package(
                    name=str(sl.get("name") or norm),
                    version=str(sl.get("version") or ""),
                    kind="pypi",
                    source=str(sl.get("local_path") or ""),
                    is_explicit=True,
                    requested_spec="unmanaged",
                    scope="local",
                    installed=True,
                    local_path=str(sl.get("local_path") or ""),
                    is_editable=bool(sl.get("editable")),
                    local_managed=False,
                )
                self.packages.append(pkg)
                by_norm[norm] = pkg

    def _base_packages(self, workspace: WorkspaceData) -> List[Package]:
        installed = {
            normalize_package_name(package.name): package
            for package in workspace.packages_for_env("default")
        }
        packages: List[Package] = []
        for spec in workspace.scopes.base_packages():
            package = installed.get(normalize_package_name(spec.name))
            if package is not None:
                package.name = spec.name
                package.is_explicit = True
                package.scope = "base"
                packages.append(package)
            else:
                packages.append(
                    Package(
                        name=spec.name,
                        version="—",
                        kind=spec.kind,
                        is_explicit=True,
                        requested_spec=spec.spec,
                        installed=False,
                        scope="base",
                    )
                )
        return packages

    def set_loading(self, message: str) -> None:
        self.loading_text = i18n.translate_dynamic(message)

    def apply_compatible_updates(self, updates: Dict[str, str]) -> None:
        self.loading_text = ""
        norm_updates = {normalize_package_name(k): v for k, v in updates.items()}
        for pkg in self.packages:
            pkg.compatible_to = norm_updates.get(normalize_package_name(pkg.name), "")
        self._cache_dirty = True

    def _rebuild_filtered(self) -> None:
        self._cache_dirty = False
        q = self.search_text.strip().lower()
        items: List[Package] = []
        for pkg in self.packages:
            if self.filter_scope == "local":
                if not pkg.is_local:
                    continue
            elif not self.base_mode and self.filter_scope == "user" and not pkg.is_explicit:
                continue
            if self.kind_filter == 1 and pkg.kind != "conda":
                continue
            if self.kind_filter == 2 and pkg.kind != "pypi":
                continue
            if q:
                hay = " ".join(
                    (
                        pkg.name,
                        pkg.version,
                        pkg.kind,
                        pkg.source,
                        pkg.requested_spec,
                        pkg.build,
                        pkg.local_path,
                    )
                ).lower()
                if q not in hay:
                    continue
            items.append(pkg)

        col = self.sort_column
        rev = self.sort_reverse
        if col in ("version", "compatible", "latest"):
            def _cmp(a: Package, b: Package) -> int:
                va = a.version if col == "version" else (a.compatible_to if col == "compatible" else a.latest)
                vb = b.version if col == "version" else (b.compatible_to if col == "compatible" else b.latest)
                res = compare_versions(va or "", vb or "")
                return -res if rev else res

            items.sort(key=cmp_to_key(_cmp))
        elif col == "size":
            items.sort(key=lambda p: p.size or 0, reverse=rev)
        else:
            def _key(p: Package):
                if col == "kind":
                    return (p.kind, p.name.lower())
                if col == "source":
                    return ((p.source or "").lower(), p.name.lower())
                if col == "spec":
                    return ((p.requested_spec or "").lower(), p.name.lower())
                return p.name.lower()

            items.sort(key=_key, reverse=rev)

        self._filtered_cache = items

    def _selected_package(self) -> Optional[Package]:
        if self.selected_key and self.selected_key in self._by_key:
            return self._by_key[self.selected_key]
        return None

    def _query_packages(self, pkgs: List[Package]) -> None:
        if not self.workspace or not pkgs:
            return
        token = self._workspace_token
        manifest = self.workspace.manifest
        platform = self.workspace.platform
        for pkg in pkgs:
            if pkg.checking_latest:
                continue
            pkg.checking_latest = True
            pkg.latest_error = ""

            def _make_cb(target: Package):
                def _cb(result: object) -> None:
                    if token != self._workspace_token:
                        return
                    target.checking_latest = False
                    if isinstance(result, Exception):
                        target.latest_error = str(result).splitlines()[0]
                    else:
                        target.latest = str(result or "")
                    self._cache_dirty = True

                return _cb

            self.app.query_latest_async(pkg, manifest, platform, _make_cb(pkg))

    def render(self) -> None:
        c = self.app.theme.colors
        ws = self.workspace

        # Header
        imgui.text_unformatted(i18n.t("Packages"))
        imgui.same_line()
        if ws is None:
            headline = i18n.t("No environment")
        elif self.base_mode:
            headline = f"{ws.name or ws.root.name} / {i18n.t('Base dependencies')}"
        else:
            headline = f"{ws.name or ws.root.name} / {self.env_name}"
        imgui.text_colored(c["muted"], headline)
        if self.loading_text:
            imgui.same_line()
            imgui.text_colored(c["accent"], f"  {self.loading_text}")
        imgui.separator()

        # Toolbar row 1: filter scope, search, type
        local_count = sum(1 for p in self.packages if p.is_local)
        if not self.base_mode:
            if imgui.radio_button(i18n.t("User-installed"), self.filter_scope == "user"):
                self.filter_scope = "user"
                self._cache_dirty = True
            imgui.same_line()
        if imgui.radio_button(i18n.t("All Packages"), self.filter_scope == "all"):
            self.filter_scope = "all"
            self._cache_dirty = True
        imgui.same_line()
        local_radio_lbl = f"{i18n.t('Local')} ({local_count})##filter_local"
        if imgui.radio_button(local_radio_lbl, self.filter_scope == "local"):
            self.filter_scope = "local"
            self._cache_dirty = True
        imgui.same_line()

        imgui.set_next_item_width(190)
        changed, self.search_text = imgui.input_text_with_hint(
            "##pkg_search", i18n.t("Search"), self.search_text
        )
        if changed:
            self._cache_dirty = True

        imgui.same_line()
        imgui.set_next_item_width(90)
        kind_labels = [i18n.t("All"), "Conda", "PyPI"]
        changed, self.kind_filter = imgui.combo("##pkg_kind", self.kind_filter, kind_labels)
        if changed:
            self._cache_dirty = True

        imgui.same_line()
        imgui.begin_disabled(ws is None)
        if imgui.button(i18n.t("Install Local…")):
            self.app.open_install_local_package()
        imgui.end_disabled()

        if self._cache_dirty:
            self._rebuild_filtered()
        visible = self._filtered_cache
        selected = self._selected_package()

        # Toolbar row 2: update & local actions
        imgui.begin_disabled(ws is None or self.checking_compat)
        if imgui.button(i18n.t("Check Compatible Updates")):
            self.app.check_compatible_updates()
        imgui.end_disabled()

        imgui.same_line()
        imgui.begin_disabled(selected is None or ws is None or selected.is_local)
        if imgui.button(i18n.t("Check Selected Latest")) and selected:
            self._query_packages([selected])
        imgui.same_line()
        if imgui.button(i18n.t("Update")) and selected:
            self.app.update_package(selected, upgrade=False)
        imgui.same_line()
        with self.app.theme.accent_button():
            if imgui.button(i18n.t("Upgrade to Latest")) and selected:
                self.app.update_package(selected, upgrade=True)
        imgui.end_disabled()

        imgui.same_line()
        imgui.begin_disabled(ws is None or not visible)
        if imgui.button(i18n.t("Check Visible Latest")):
            self._query_packages([p for p in visible[:40] if not p.is_local])
        imgui.end_disabled()

        if selected is not None and selected.is_local and ws is not None:
            imgui.same_line()
            if selected.local_managed:
                with self.app.theme.danger_button():
                    if imgui.button(i18n.t("Remove Local")):
                        self.app.remove_local_package(selected)
            else:
                with self.app.theme.accent_button():
                    if imgui.button(i18n.t("Add to Pixi…")):
                        self.app.open_install_local_package(
                            initial_path=selected.local_path,
                            initial_name=selected.name,
                        )

        imgui.same_line()
        imgui.text_colored(
            c["muted"],
            i18n.translate_dynamic(f"{len(visible)} / {len(self.packages)}"),
        )

        # Table + details
        detail_h = 136.0
        table_h = max(140.0, imgui.get_content_region_avail().y - detail_h - 8.0)

        table_flags = (
            imgui.TableFlags_.borders
            | imgui.TableFlags_.row_bg
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.sortable
            | imgui.TableFlags_.scroll_y
            | imgui.TableFlags_.sizing_stretch_prop
        )
        col_keys = ("name", "version", "compatible", "latest", "kind", "spec", "size", "source")
        if imgui.begin_table("##packages_table", 8, table_flags, ImVec2(0, table_h)):
            imgui.table_setup_scroll_freeze(0, 1)
            imgui.table_setup_column(i18n.t("Name"), imgui.TableColumnFlags_.default_sort | imgui.TableColumnFlags_.width_stretch, 1.5, 0)
            imgui.table_setup_column(i18n.t("Version"), imgui.TableColumnFlags_.width_fixed, 100.0, 1)
            imgui.table_setup_column(i18n.t("Compatible"), imgui.TableColumnFlags_.width_fixed, 100.0, 2)
            imgui.table_setup_column(i18n.t("Latest"), imgui.TableColumnFlags_.width_fixed, 100.0, 3)
            imgui.table_setup_column(i18n.t("Type"), imgui.TableColumnFlags_.width_fixed, 66.0, 4)
            imgui.table_setup_column(i18n.t("Spec"), imgui.TableColumnFlags_.width_fixed, 110.0, 5)
            imgui.table_setup_column(i18n.t("Size"), imgui.TableColumnFlags_.width_fixed, 78.0, 6)
            imgui.table_setup_column(i18n.t("Channel"), imgui.TableColumnFlags_.width_stretch, 1.0, 7)
            imgui.table_headers_row()

            # Sync sorting
            sort_specs = imgui.table_get_sort_specs()
            if sort_specs is not None and sort_specs.specs_dirty:
                if sort_specs.specs_count > 0:
                    spec = sort_specs.get_specs(0)
                    if 0 <= spec.column_user_id < len(col_keys):
                        self.sort_column = col_keys[spec.column_user_id]
                        self.sort_reverse = spec.sort_direction == imgui.SortDirection.descending
                        self._rebuild_filtered()
                        visible = self._filtered_cache
                sort_specs.specs_dirty = False

            clipper = imgui.ListClipper()
            clipper.begin(len(visible))
            while clipper.step():
                for i in range(clipper.display_start, clipper.display_end):
                    pkg = visible[i]
                    pkey = self._pkg_key(pkg)
                    is_sel = pkey == self.selected_key

                    if pkg.latest_error:
                        row_color = c["danger"]
                    elif pkg.latest and pkg.version and compare_versions(pkg.latest, pkg.version) > 0:
                        row_color = c["success"]
                    elif pkg.compatible_to and not pkg.latest:
                        row_color = c["warning"]
                    elif pkg.is_local:
                        row_color = c["local"]
                    elif pkg.kind.lower() == "pypi":
                        row_color = c["accent"]
                    else:
                        row_color = None

                    imgui.table_next_row()
                    imgui.table_set_column_index(0)
                    label = f"{pkg.name}##pkg_{i}"
                    if row_color is not None:
                        imgui.push_style_color(imgui.Col_.text, row_color)
                    clicked, _ = imgui.selectable(
                        label,
                        is_sel,
                        imgui.SelectableFlags_.span_all_columns | imgui.SelectableFlags_.allow_double_click,
                    )
                    if row_color is not None:
                        imgui.pop_style_color()
                    if clicked:
                        self.selected_key = pkey
                    if imgui.begin_popup_context_item(f"##pkg_ctx_{i}"):
                        self.selected_key = pkey
                        if pkg.is_local:
                            if pkg.local_path and imgui.menu_item_simple(i18n.t("Open Source Folder")):
                                self.app.open_path(pkg.local_path)
                            if pkg.local_path and imgui.menu_item_simple(i18n.t("Copy Local Path")):
                                copy_text(pkg.local_path)
                            if pkg.local_managed:
                                if imgui.menu_item_simple(i18n.t("Remove Local Package")):
                                    self.app.remove_local_package(pkg)
                            else:
                                if imgui.menu_item_simple(i18n.t("Add to Pixi…")):
                                    self.app.open_install_local_package(
                                        initial_path=pkg.local_path,
                                        initial_name=pkg.name,
                                    )
                            imgui.separator()
                        else:
                            if imgui.menu_item_simple(i18n.t("Check Selected Latest")):
                                self._query_packages([pkg])
                            if imgui.menu_item_simple(i18n.t("Update to compatible")):
                                self.app.update_package(pkg, upgrade=False)
                            if imgui.menu_item_simple(i18n.t("Upgrade to Latest")):
                                self.app.update_package(pkg, upgrade=True)
                            imgui.separator()
                        if imgui.menu_item_simple(i18n.t("Copy Name")):
                            copy_text(pkg.name)
                        if imgui.menu_item_simple(i18n.t("Copy Version")):
                            copy_text(pkg.version)
                        if imgui.menu_item_simple(i18n.t("Full Details")):
                            self._show_full_details(pkg)
                        imgui.end_popup()

                    if row_color is not None:
                        imgui.push_style_color(imgui.Col_.text, row_color)

                    imgui.table_set_column_index(1)
                    if not pkg.installed:
                        imgui.text_colored(c["warning"], i18n.t("(not installed)"))
                    else:
                        imgui.text_unformatted(pkg.version)

                    imgui.table_set_column_index(2)
                    if pkg.compatible_to:
                        imgui.text_colored(c["warning"], pkg.compatible_to)
                    else:
                        imgui.text_colored(c["muted"], "—")

                    imgui.table_set_column_index(3)
                    if pkg.checking_latest:
                        imgui.text_colored(c["accent"], "…")
                    elif pkg.latest_error:
                        imgui.text_colored(c["danger"], i18n.t("Error"))
                    elif pkg.latest:
                        has_newer = pkg.version and compare_versions(pkg.latest, pkg.version) > 0
                        imgui.text_colored(c["success"] if has_newer else c["muted"], pkg.latest)
                    else:
                        imgui.text_colored(c["muted"], "—")

                    imgui.table_set_column_index(4)
                    if pkg.is_local:
                        imgui.text_unformatted("Local (e)" if pkg.is_editable else "Local")
                    else:
                        imgui.text_unformatted("PyPI" if pkg.kind.lower() == "pypi" else "Conda")

                    imgui.table_set_column_index(5)
                    imgui.text_unformatted(pkg.requested_spec or "—")

                    imgui.table_set_column_index(6)
                    imgui.text_unformatted(format_size(pkg.size) if pkg.size else "—")

                    imgui.table_set_column_index(7)
                    source_display = (
                        shorten_path(pkg.local_path, 42)
                        if pkg.is_local and pkg.local_path
                        else truncate_text(pkg.source or "—", 36)
                    )
                    imgui.text_unformatted(source_display)

                    if row_color is not None:
                        imgui.pop_style_color()
            clipper.end()
            imgui.end_table()

        # Package details footer
        imgui.spacing()
        no_scroll = imgui.WindowFlags_.no_scrollbar | imgui.WindowFlags_.no_scroll_with_mouse
        if imgui.begin_child("##pkg_details", ImVec2(0, detail_h), imgui.ChildFlags_.borders, no_scroll):
            if selected is None:
                imgui.text_colored(c["muted"], i18n.t("Select a package to view details."))
            else:
                imgui.text_unformatted(f"{selected.name}  {selected.version}")
                imgui.same_line()
                if imgui.small_button(i18n.t("Copy Name")):
                    copy_text(selected.name)
                if selected.is_local and selected.local_path:
                    imgui.same_line()
                    if imgui.small_button(i18n.t("Open Source Folder")):
                        self.app.open_path(selected.local_path)
                    imgui.same_line()
                    if imgui.small_button(i18n.t("Copy Local Path")):
                        copy_text(selected.local_path)
                imgui.same_line()
                if imgui.small_button(i18n.t("Full Details")):
                    self._show_full_details(selected)
                imgui.separator()

                if imgui.begin_table("##pkg_det_grid", 4, imgui.TableFlags_.sizing_stretch_prop):
                    imgui.table_setup_column("k1", imgui.TableColumnFlags_.width_fixed, 86.0)
                    imgui.table_setup_column("v1", imgui.TableColumnFlags_.width_stretch)
                    imgui.table_setup_column("k2", imgui.TableColumnFlags_.width_fixed, 86.0)
                    imgui.table_setup_column("v2", imgui.TableColumnFlags_.width_stretch)

                    type_label = (
                        ("Local (editable)" if selected.is_editable else "Local")
                        if selected.is_local
                        else ("PyPI" if selected.kind == "pypi" else "Conda")
                    )
                    source_label = selected.local_path if selected.is_local and selected.local_path else (selected.source or "—")
                    pairs = [
                        ("Type", type_label, "Build", selected.build or "—"),
                        ("Spec", selected.requested_spec or "—", "License", selected.license or "—"),
                        ("Local path" if selected.is_local else "Channel", source_label, "Size", format_size(selected.size) if selected.size else "—"),
                        ("Platform", selected.platform or "—", "Dependencies", str(len(selected.depends))),
                    ]
                    for k1, v1, k2, v2 in pairs:
                        imgui.table_next_row()
                        imgui.table_set_column_index(0)
                        imgui.text_colored(c["muted"], i18n.t(k1))
                        imgui.table_set_column_index(1)
                        imgui.text_unformatted(v1)
                        imgui.table_set_column_index(2)
                        imgui.text_colored(c["muted"], i18n.t(k2))
                        imgui.table_set_column_index(3)
                        imgui.text_unformatted(v2)
                    imgui.end_table()
        imgui.end_child()

    def _show_full_details(self, pkg: Package) -> None:
        lines = [
            f"Name: {pkg.name}",
            f"Version: {pkg.version or '(not installed)'}",
            f"Type: {pkg.kind}",
            f"Build: {pkg.build or '—'}",
            f"Requested spec: {pkg.requested_spec or '—'}",
            f"Explicit: {pkg.is_explicit}",
            f"Channel / Source: {pkg.source or '—'}",
            f"License: {pkg.license or '—'}",
            f"Size: {format_size(pkg.size) if pkg.size else '—'}",
            f"Platform: {pkg.platform or '—'}",
            f"File: {pkg.file_name or '—'}",
            f"URL: {pkg.url or '—'}",
            f"Compatible update: {pkg.compatible_to or '—'}",
            f"Latest: {pkg.latest or pkg.latest_error or '—'}",
        ]
        if pkg.depends:
            lines.append("\nDepends:")
            lines.extend("  - " + d for d in pkg.depends)
        if pkg.constrains:
            lines.append("\nConstrains:")
            lines.extend("  - " + d for d in pkg.constrains)
        self.app.modals.show_info(
            f"{pkg.name} {pkg.version}",
            f"{pkg.name} ({pkg.kind})",
            details="\n".join(lines),
        )
