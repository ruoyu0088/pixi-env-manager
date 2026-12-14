"""Installed packages browser, filtering, sorting, and update discovery for ImGui UI."""

from __future__ import annotations

from functools import cmp_to_key
from typing import Dict, List, Optional

from imgui_bundle import ImVec2, imgui

from .. import i18n
from ..manifest import normalize_package_name
from ..models import Package, WorkspaceData
from ..util import format_size, truncate_text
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
        self.loading_text = ""
        if workspace is None:
            self.packages = []
        elif base_mode:
            self.packages = self._base_packages(workspace, env_name)
        else:
            self.packages = list(workspace.packages_for_env(env_name))
        self._by_key = {self._pkg_key(p): p for p in self.packages}
        if self.selected_key not in self._by_key:
            self.selected_key = self._pkg_key(self.packages[0]) if self.packages else None
        self._cache_dirty = True

    def _base_packages(self, workspace: WorkspaceData, env_name: str) -> List[Package]:
        installed = {
            (p.kind, normalize_package_name(p.name)): p
            for p in workspace.packages_for_env(env_name)
        }
        result: List[Package] = []
        seen = set()
        for kind, deps in (
            ("conda", workspace.base_dependencies),
            ("pypi", workspace.base_pypi_dependencies),
        ):
            for name, spec in sorted(deps.items()):
                norm = normalize_package_name(name)
                if (kind, norm) in seen:
                    continue
                seen.add((kind, norm))
                found = installed.get((kind, norm))
                if found is not None:
                    pkg = Package(
                        name=found.name,
                        version=found.version,
                        build=found.build,
                        kind=found.kind,
                        source=found.source,
                        is_explicit=True,
                        requested_spec=spec,
                        license=found.license,
                        size=found.size,
                        url=found.url,
                        depends=list(found.depends),
                        constrains=list(found.constrains),
                        platform=found.platform,
                        file_name=found.file_name,
                        latest=found.latest,
                        latest_error=found.latest_error,
                        checking_latest=found.checking_latest,
                        compatible_to=found.compatible_to,
                        scope="base",
                        installed=True,
                    )
                else:
                    pkg = Package(
                        name=name,
                        version="",
                        build="",
                        kind=kind,
                        source="manifest",
                        is_explicit=True,
                        requested_spec=spec,
                        scope="base",
                        installed=False,
                    )
                result.append(pkg)
        return result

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
            if not self.base_mode and self.filter_scope == "user" and not pkg.is_explicit:
                continue
            if self.kind_filter == 1 and pkg.kind != "conda":
                continue
            if self.kind_filter == 2 and pkg.kind != "pypi":
                continue
            if q:
                hay = " ".join(
                    (pkg.name, pkg.version, pkg.kind, pkg.source, pkg.requested_spec, pkg.build)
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
        if not self.base_mode:
            if imgui.radio_button(i18n.t("User-installed"), self.filter_scope == "user"):
                self.filter_scope = "user"
                self._cache_dirty = True
            imgui.same_line()
            if imgui.radio_button(i18n.t("All Packages"), self.filter_scope == "all"):
                self.filter_scope = "all"
                self._cache_dirty = True
            imgui.same_line()

        imgui.set_next_item_width(210)
        changed, self.search_text = imgui.input_text_with_hint(
            "##pkg_search", i18n.t("Search"), self.search_text
        )
        if changed:
            self._cache_dirty = True

        imgui.same_line()
        imgui.set_next_item_width(95)
        kind_labels = [i18n.t("All"), "Conda", "PyPI"]
        changed, self.kind_filter = imgui.combo("##pkg_kind", self.kind_filter, kind_labels)
        if changed:
            self._cache_dirty = True

        if self._cache_dirty:
            self._rebuild_filtered()
        visible = self._filtered_cache
        selected = self._selected_package()

        # Toolbar row 2: update actions
        imgui.begin_disabled(ws is None or self.checking_compat)
        if imgui.button(i18n.t("Check Compatible Updates")):
            self.app.check_compatible_updates()
        imgui.end_disabled()

        imgui.same_line()
        imgui.begin_disabled(selected is None or ws is None)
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
            self._query_packages(visible[:40])
        imgui.end_disabled()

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

                    imgui.table_next_row()
                    imgui.table_set_column_index(0)
                    label = f"{pkg.name}##pkg_{i}"
                    clicked, _ = imgui.selectable(
                        label,
                        is_sel,
                        imgui.SelectableFlags_.span_all_columns | imgui.SelectableFlags_.allow_double_click,
                    )
                    if clicked:
                        self.selected_key = pkey
                    if imgui.begin_popup_context_item(f"##pkg_ctx_{i}"):
                        self.selected_key = pkey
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

                    imgui.table_set_column_index(1)
                    if not pkg.installed:
                        imgui.text_colored(c["warning"], i18n.t("(not installed)"))
                    else:
                        imgui.text_unformatted(pkg.version)

                    imgui.table_set_column_index(2)
                    if pkg.compatible_to:
                        imgui.text_colored(c["success"], pkg.compatible_to)
                    else:
                        imgui.text_colored(c["muted"], "—")

                    imgui.table_set_column_index(3)
                    if pkg.checking_latest:
                        imgui.text_colored(c["accent"], "…")
                    elif pkg.latest_error:
                        imgui.text_colored(c["danger"], i18n.t("Error"))
                    elif pkg.latest:
                        has_newer = pkg.version and compare_versions(pkg.latest, pkg.version) > 0
                        imgui.text_colored(c["accent"] if has_newer else c["muted"], pkg.latest)
                    else:
                        imgui.text_colored(c["muted"], "—")

                    imgui.table_set_column_index(4)
                    imgui.text_unformatted("PyPI" if pkg.kind == "pypi" else "Conda")

                    imgui.table_set_column_index(5)
                    imgui.text_unformatted(pkg.requested_spec or "—")

                    imgui.table_set_column_index(6)
                    imgui.text_unformatted(format_size(pkg.size) if pkg.size else "—")

                    imgui.table_set_column_index(7)
                    imgui.text_unformatted(truncate_text(pkg.source or "—", 36))
            clipper.end()
            imgui.end_table()

        # Package details footer
        imgui.spacing()
        if imgui.begin_child("##pkg_details", ImVec2(0, detail_h), imgui.ChildFlags_.borders):
            if selected is None:
                imgui.text_colored(c["muted"], i18n.t("Select a package to view details."))
            else:
                imgui.text_unformatted(f"{selected.name}  {selected.version}")
                imgui.same_line()
                if imgui.small_button(i18n.t("Copy Name")):
                    copy_text(selected.name)
                imgui.same_line()
                if imgui.small_button(i18n.t("Full Details")):
                    self._show_full_details(selected)
                imgui.separator()

                if imgui.begin_table("##pkg_det_grid", 4, imgui.TableFlags_.sizing_stretch_prop):
                    imgui.table_setup_column("k1", imgui.TableColumnFlags_.width_fixed, 86.0)
                    imgui.table_setup_column("v1", imgui.TableColumnFlags_.width_stretch)
                    imgui.table_setup_column("k2", imgui.TableColumnFlags_.width_fixed, 86.0)
                    imgui.table_setup_column("v2", imgui.TableColumnFlags_.width_stretch)

                    pairs = [
                        ("Type", "PyPI" if selected.kind == "pypi" else "Conda", "Build", selected.build or "—"),
                        ("Spec", selected.requested_spec or "—", "License", selected.license or "—"),
                        ("Channel", selected.source or "—", "Size", format_size(selected.size) if selected.size else "—"),
                        ("Platform", selected.platform or "—", "Depends", str(len(selected.depends))),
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
