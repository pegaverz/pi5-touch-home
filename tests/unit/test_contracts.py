#!/usr/bin/env python3
"""Osztályközi attribútum-szerződések ellenőrzése (AST alapú, GTK nélkül).

Ellenőrzi, hogy a src/*.py modulok által más modulok osztályain (Launcher,
SettingsFrame, TilesManager, TileContextMenu, NavigationController,
AppSwitcher, QuickSettingsPanel, PowerMenu, VolumePopover, AppsPage,
AndroidHeader, AndroidSplash, AndroidCategory) használt mezők és metódusok
ténylegesen léteznek-e a célosztályban — közvetlen elérésnél, getattr()-nél és
hasattr()-nél egyaránt.
"""
import ast
import pathlib
import unittest

import _helpers  # noqa: F401  # saját HOME a tesztnek

SRC_DIR = pathlib.Path(__file__).resolve().parents[2] / "src"

# Célosztályok: (fájlnév, osztálynév)
TARGET_CLASSES = {
    "Launcher": ("launcher.py", "Launcher"),
    "SettingsFrame": ("settings_frame.py", "SettingsFrame"),
    "TilesManager": ("tiles.py", "TilesManager"),
    "TileContextMenu": ("tiles.py", "TileContextMenu"),
    "NavigationController": ("navigation.py", "NavigationController"),
    "AppSwitcher": ("app_switcher.py", "AppSwitcher"),
    "QuickSettingsPanel": ("quick_settings.py", "QuickSettingsPanel"),
    "PowerMenu": ("power_menu.py", "PowerMenu"),
    "VolumePopover": ("volume_popover.py", "VolumePopover"),
    "AppsPage": ("apps_page.py", "AppsPage"),
    "AndroidHeader": ("android_header.py", "AndroidHeader"),
    "AndroidSplash": ("android_splash.py", "AndroidSplash"),
    "AndroidCategory": ("settings_android.py", "AndroidCategory"),
}

# Launcher attribútumok típus-leképezése a láncolt ellenőrzésekhez
LAUNCHER_ATTR_TYPES = {
    "settings_frame": "SettingsFrame",
    "tiles_mgr": "TilesManager",
    "nav": "NavigationController",
    "app_switcher": "AppSwitcher",
    "quick_settings": "QuickSettingsPanel",
    "power_menu": "PowerMenu",
    "vol_popover": "VolumePopover",
    "apps_page": "AppsPage",
    "android_header": "AndroidHeader",
    "android_splash": "AndroidSplash",
}

SUB_ATTR_TYPES = {
    ("TilesManager", "ctx_menu"): "TileContextMenu",
}

# Csak a GTK / Gio / külső bázisosztályból örökölt valódi attribútumok
# (a kód ezeket valódi GTK-példányként hívja).
EXTERNAL_INHERITED = {
    "Launcher": {"present", "quit", "add_window", "get_windows", "get_active_window", "activate", "run", "connect", "props"},
}

# Külső modul / nem-Launcher objektum fájlok, ahol az "app" más típusú (pl. Gtk.Application vagy Gio.AppInfo)
SKIP_APP_ALIAS_FILES = {
    "clean_lock.py",  # saját Gtk.Application példány
    "apps_page.py",   # az "app" paraméter gyakran Gio.AppInfo példány
}

# Helyi változók, amelyek biztosan a Launcher példányra mutatnak (safe_mode stb. külön kezelve)
EXCLUDED_FILES = {
    "safe_mode.py",  # stub osztályok, amik a Launchert helyettesítik
}


def _collect_class_members(tree, class_name):
    """Visszaadja az osztály összes definiált mezőjét és metódusát."""
    classes = {n.name: n for n in tree.body if isinstance(n, ast.ClassDef)}
    if class_name not in classes:
        raise KeyError(f"Hiányzó osztály: {class_name}")
    members = set()

    def walk_cls(cls_node):
        # Szülőosztályok azonos fájlból
        for base in cls_node.bases:
            if isinstance(base, ast.Name) and base.id in classes:
                walk_cls(classes[base.id])
        for item in cls_node.body:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                members.add(item.name)
                # Metóduson belüli self.<attr> = ... gyűjtése
                for node in ast.walk(item):
                    if isinstance(node, ast.Assign):
                        for tgt in node.targets:
                            if (
                                isinstance(tgt, ast.Attribute)
                                and isinstance(tgt.value, ast.Name)
                                and tgt.value.id == "self"
                            ):
                                members.add(tgt.attr)
                    elif isinstance(node, ast.AnnAssign):
                        tgt = node.target
                        if (
                            isinstance(tgt, ast.Attribute)
                            and isinstance(tgt.value, ast.Name)
                            and tgt.value.id == "self"
                        ):
                            members.add(tgt.attr)
                    elif isinstance(node, ast.AugAssign):
                        tgt = node.target
                        if (
                            isinstance(tgt, ast.Attribute)
                            and isinstance(tgt.value, ast.Name)
                            and tgt.value.id == "self"
                        ):
                            members.add(tgt.attr)
                    elif (
                        isinstance(node, ast.Call)
                        and isinstance(node.func, ast.Name)
                        and node.func.id == "setattr"
                        and len(node.args) == 3
                        and isinstance(node.args[0], ast.Name)
                        and node.args[0].id == "self"
                        and isinstance(node.args[1], ast.Constant)
                        and isinstance(node.args[1].value, str)
                    ):
                        members.add(node.args[1].value)
            elif isinstance(item, ast.Assign):
                for tgt in item.targets:
                    if isinstance(tgt, ast.Name):
                        members.add(tgt.id)
            elif isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                members.add(item.target.id)

    walk_cls(classes[class_name])
    return members


def _load_all_members():
    cache = {}
    trees = {}
    for cls_key, (fname, cls_name) in TARGET_CLASSES.items():
        if fname not in trees:
            trees[fname] = ast.parse((SRC_DIR / fname).read_text(encoding="utf-8"), filename=fname)
        members = _collect_class_members(trees[fname], cls_name)
        members |= EXTERNAL_INHERITED.get(cls_key, set())
        cache[cls_key] = members
    return cache


def _expr_type(node, env):
    """Megbecsüli egy AST kifejezés osztálytípusát a lokális típus-környezet alapján."""
    if isinstance(node, ast.Name):
        return env.get(node.id)
    if isinstance(node, ast.Attribute):
        base_t = _expr_type(node.value, env)
        if base_t == "Launcher":
            return LAUNCHER_ATTR_TYPES.get(node.attr)
        if base_t is not None:
            mapped = SUB_ATTR_TYPES.get((base_t, node.attr))
            if mapped is not None:
                return mapped
            if node.attr == "app" and base_t != "Launcher":
                return "Launcher"
            if node.attr in ("frame", "f") and base_t != "SettingsFrame":
                return "SettingsFrame"
            if node.attr == "tiles_mgr" and base_t != "TilesManager":
                return "TilesManager"
            return None
        if node.attr == "app" and isinstance(node.value, ast.Name) and node.value.id == "self":
            return "Launcher"
        if node.attr in ("frame", "f") and isinstance(node.value, ast.Name) and node.value.id == "self":
            return "SettingsFrame"
        if node.attr == "tiles_mgr" and isinstance(node.value, ast.Name) and node.value.id == "self":
            return "TilesManager"
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "getattr"
        and len(node.args) >= 2
        and isinstance(node.args[1], ast.Constant)
        and isinstance(node.args[1].value, str)
    ):
        base_t = _expr_type(node.args[0], env)
        attr = node.args[1].value
        if base_t == "Launcher":
            return LAUNCHER_ATTR_TYPES.get(attr)
        if base_t is not None:
            return SUB_ATTR_TYPES.get((base_t, attr))
    return None


def _scan_file(path, all_members):
    """Összegyűjti a fájlban található összes ismeretlen attribútum-elérést."""
    fname = path.name
    if fname in EXCLUDED_FILES:
        return []
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=fname)
    findings = []

    def check_attr(base_type, attr, lineno, kind):
        if base_type is None or base_type not in all_members:
            return
        if attr.startswith("__") and attr.endswith("__"):
            return
        if attr not in all_members[base_type]:
            findings.append((fname, lineno, base_type, attr, kind))

    def scan_scope(stmts, base_env, current_cls=None):
        env = dict(base_env)
        for stmt in stmts:
            # Lokális típus-aliasok frissítése (pl. app = self.app, fr = getattr(self.app, "settings_frame", None))
            if isinstance(stmt, ast.Assign):
                rhs_t = _expr_type(stmt.value, env)
                for tgt in stmt.targets:
                    if isinstance(tgt, ast.Name):
                        if rhs_t is not None:
                            env[tgt.id] = rhs_t
                        elif tgt.id in env and not isinstance(stmt.value, ast.IfExp):
                            # Ne tartsunk meg elavult típust, ha másra írták át
                            del env[tgt.id]
                    elif isinstance(tgt, ast.Tuple) and isinstance(stmt.value, ast.Tuple):
                        for t_el, v_el in zip(tgt.elts, stmt.value.elts, strict=False):
                            if isinstance(t_el, ast.Name):
                                vt = _expr_type(v_el, env)
                                if vt is not None:
                                    env[t_el.id] = vt
            elif isinstance(stmt, ast.If):
                # Kifejezések vizsgálata a tesztben
                _visit_expr(stmt.test, env)
                scan_scope(stmt.body, env, current_cls)
                scan_scope(stmt.orelse, env, current_cls)
                continue
            elif isinstance(stmt, (ast.For, ast.AsyncFor)):
                _visit_expr(stmt.iter, env)
                scan_scope(stmt.body, env, current_cls)
                scan_scope(stmt.orelse, env, current_cls)
                continue
            elif isinstance(stmt, ast.While):
                _visit_expr(stmt.test, env)
                scan_scope(stmt.body, env, current_cls)
                scan_scope(stmt.orelse, env, current_cls)
                continue
            elif isinstance(stmt, (ast.With, ast.AsyncWith)):
                for item in stmt.items:
                    _visit_expr(item.context_expr, env)
                scan_scope(stmt.body, env, current_cls)
                continue
            elif isinstance(stmt, ast.Try):
                scan_scope(stmt.body, env, current_cls)
                for h in stmt.handlers:
                    scan_scope(h.body, env, current_cls)
                scan_scope(stmt.orelse, env, current_cls)
                scan_scope(stmt.finalbody, env, current_cls)
                continue
            elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                fn_env = dict(env)
                # Paraméterek árnyékolása (kivéve ismert típusnevű paraméterek)
                arg_names = [a.arg for a in stmt.args.args + stmt.args.kwonlyargs]
                for an in arg_names:
                    if an == "self" and current_cls in TARGET_CLASSES:
                        fn_env["self"] = current_cls
                    elif an == "app" and fname not in SKIP_APP_ALIAS_FILES:
                        fn_env["app"] = "Launcher"
                    elif an == "frame" and fname.startswith("settings_"):
                        fn_env["frame"] = "SettingsFrame"
                    elif an in fn_env and an != "self":
                        del fn_env[an]
                # Árnyékolatlan self.app / self.f / self.frame alapértelmezett kezelése _expr_type-ban
                if current_cls in ("SettingsFrame",):
                    fn_env["self"] = "SettingsFrame"
                scan_scope(stmt.body, fn_env, current_cls)
                continue
            elif isinstance(stmt, ast.ClassDef):
                cls_key = stmt.name if (fname, stmt.name) in TARGET_CLASSES.values() else None
                # Kategóriamodulokban a self.f mindig SettingsFrame, self.app Launcher
                scan_scope(stmt.body, {}, current_cls=cls_key or stmt.name)
                continue

            _visit_expr(stmt, env)

    def _visit_expr(node, env):
        # Ne lépjünk be al-függvényekbe/osztályokba itt (azokat a scan_scope kezeli)
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            _visit_expr(child, env)

        if isinstance(node, ast.Attribute):
            # Csak akkor ellenőrizzük, ha nem sima értékadás bal oldala saját self-en kívül
            bt = _expr_type(node.value, env)
            if bt is not None:
                # Kihagyjuk a saját osztályon belüli self.x elérést, mert azt a saját osztály definiálhatja dinamikusan
                is_self_same = (
                    isinstance(node.value, ast.Name)
                    and node.value.id == "self"
                    and env.get("self") == bt
                )
                if not is_self_same:
                    check_attr(bt, node.attr, node.lineno, "attr")
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in ("getattr", "hasattr")
            and len(node.args) >= 2
            and isinstance(node.args[1], ast.Constant)
            and isinstance(node.args[1].value, str)
        ):
            bt = _expr_type(node.args[0], env)
            if bt is not None:
                is_self_same = (
                    isinstance(node.args[0], ast.Name)
                    and node.args[0].id == "self"
                    and env.get("self") == bt
                )
                if not is_self_same:
                    check_attr(bt, node.args[1].value, node.lineno, node.func.id)

    scan_scope(tree.body, {})
    return findings


class CrossModuleContractTest(unittest.TestCase):
    def test_all_cross_module_contracts(self):
        all_members = _load_all_members()
        all_findings = []
        for path in sorted(SRC_DIR.glob("*.py")):
            all_findings.extend(_scan_file(path, all_members))
        # Duplikátumok szűrése stabil sorrendben
        seen = set()
        uniq = []
        for item in all_findings:
            if item not in seen:
                seen.add(item)
                uniq.append(item)
        if uniq:
            lines = [
                f"{fname}:{ln} ({kind}): {bt}.{attr} nem létezik a valódi {bt} osztályban"
                for fname, ln, bt, attr, kind in uniq
            ]
            self.fail("Hiányzó osztályközi attribútumok/metódusok:\n" + "\n".join(lines))


if __name__ == "__main__":
    unittest.main()
