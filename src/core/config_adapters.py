"""六大開源二遊工具之統一設定檔無損讀寫轉接器。

每個轉接器將工具各自異質的 YAML / JSON 設定檔抽象成統一的欄位模型（路徑、選項、日常開關），
寫回時完整保留原始檔案的註解與未涉及欄位，避免破壞原工具設定。
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import re
from typing import Any, Optional

from src.storage import write_text_atomic


@dataclass
class ConfigField:
    key: str
    label: str
    kind: str  # "path_exe" | "bool" | "select" | "text"
    value: Any
    section: str = "基本設定"  # "基本設定" | "日常任務開關"
    options: tuple[str, ...] = ()
    hint: str = ""


@dataclass
class LoadedToolConfig:
    tool_id: str
    game: str
    title: str
    config_files: list[Path]
    initialized: bool
    fields: list[ConfigField] = field(default_factory=list)
    info_message: str = ""


# ------------------------------------------------------------------
# 無損讀寫輔助函式
# ------------------------------------------------------------------
def _write_text_atomic(path: Path, text: str) -> None:
    write_text_atomic(path, text)


class ConfigFileError(RuntimeError):
    """設定檔存在但無法解析（非標準 JSON、非物件）時拋出；寫入端據此拒絕覆寫，以保護使用者原有設定。"""

    def __init__(self, path: Path, reason: str) -> None:
        super().__init__(f"{path.name} {reason}，為保護原檔已拒絕寫入。請先修復或移除該檔案後再試。")
        self.path = path


def _read_json_safe(path: Path) -> Optional[dict[str, Any]]:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _read_json_strict(path: Path) -> Optional[dict[str, Any]]:
    """檔案不存在回傳 None；存在但無法解析或頂層不是物件則拋出 ConfigFileError（絕不當作空設定）。"""
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError as exc:  # JSONDecodeError、UnicodeDecodeError 皆為 ValueError
        raise ConfigFileError(path, f"無法解析（{exc}）") from exc
    if not isinstance(data, dict):
        raise ConfigFileError(path, "頂層不是 JSON 物件")
    return data


def _write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    _write_text_atomic(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


_YAML_LEADING_SPECIAL = frozenset("-?:,&*!|>'\"%@`")
_YAML_ALWAYS_QUOTE_CHARS = frozenset("#{}[]'\"")


def _split_yaml_value_and_comment(rest: str) -> tuple[str, str]:
    """將 YAML 鍵後方的內容切分為 (值字串, 保留前導空白之行尾註解)，避開引號內部的 #。"""
    in_single = False
    in_double = False
    i = 0
    n = len(rest)
    while i < n:
        ch = rest[i]
        if in_single:
            if ch == "'":
                if i + 1 < n and rest[i + 1] == "'":
                    i += 2
                    continue
                in_single = False
        elif in_double:
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                in_double = False
        else:
            if ch == "'":
                in_single = True
            elif ch == '"':
                in_double = True
            elif ch == "#" and (i == 0 or rest[i - 1].isspace()):
                # 連同 # 前方的空白一起歸入 comment，以便無損寫回
                ws_start = i
                while ws_start > 0 and rest[ws_start - 1].isspace():
                    ws_start -= 1
                return rest[:ws_start].strip(), rest[ws_start:]
        i += 1
    return rest.strip(), ""


def _parse_yaml_scalar(raw: str) -> Any:
    val = raw.strip()
    if len(val) >= 2 and val[0] == "'" and val[-1] == "'":
        return val[1:-1].replace("''", "'")
    if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
        try:
            decoded = json.loads(val)
            if isinstance(decoded, str):
                return decoded
        except json.JSONDecodeError:
            pass
        return val[1:-1]
    low = val.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    return val


def _format_yaml_scalar(val: Any) -> str:
    if isinstance(val, bool):
        return "true" if val else "false"
    s = str(val)
    if s == "":
        return "''"
    if "\n" in s or "\r" in s:
        return json.dumps(s, ensure_ascii=False)
    is_win_path = bool(re.match(r"^[A-Za-z]:\\", s))
    needs_quote = (
        s != s.strip()
        or s[0] in _YAML_LEADING_SPECIAL
        or any(ch in _YAML_ALWAYS_QUOTE_CHARS for ch in s)
        or ": " in s
        or s.endswith(":")
        or (":" in s and not is_win_path)
    )
    if needs_quote:
        escaped = s.replace("'", "''")
        return f"'{escaped}'"
    return s


def _read_yaml_kv(text: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for line in text.splitlines():
        if not line or line.startswith((" ", "\t", "#", "-")):
            continue
        m = re.match(r"^([A-Za-z0-9_]+)\s*:\s*(.*)$", line)
        if not m:
            continue
        key = m.group(1)
        val_part, _comment = _split_yaml_value_and_comment(m.group(2))
        result[key] = _parse_yaml_scalar(val_part)
    return result


def _update_yaml_kv_lossless(text: str, updates: dict[str, Any]) -> str:
    lines = text.splitlines()
    seen: set[str] = set()
    new_lines: list[str] = []

    for line in lines:
        m = re.match(r"^([A-Za-z0-9_]+)\s*:\s*(.*)$", line)
        if m and m.group(1) in updates:
            key = m.group(1)
            seen.add(key)
            _val_part, comment = _split_yaml_value_and_comment(m.group(2))
            formatted = _format_yaml_scalar(updates[key])
            new_lines.append(f"{key}: {formatted}{comment}")
        else:
            new_lines.append(line)

    for key, val in updates.items():
        if key not in seen:
            new_lines.append(f"{key}: {_format_yaml_scalar(val)}")

    return "\n".join(new_lines) + "\n"


def _read_zzz_group_enabled(text: str) -> dict[str, bool]:
    result: dict[str, bool] = {}
    current_id: Optional[str] = None
    for line in text.splitlines():
        m_id = re.match(r"^\s*-\s*app_id\s*:\s*(\S+)", line)
        if m_id:
            current_id = m_id.group(1).strip().strip("'\"")
            continue
        if current_id:
            m_en = re.match(r"^\s*enabled\s*:\s*(true|false)", line, re.IGNORECASE)
            if m_en:
                result[current_id] = m_en.group(1).lower() == "true"
                current_id = None
    return result


def _update_zzz_group_enabled(text: str, updates: dict[str, bool]) -> str:
    lines = text.splitlines()
    current_id: Optional[str] = None
    out: list[str] = []
    for line in lines:
        m_id = re.match(r"^\s*-\s*app_id\s*:\s*(\S+)", line)
        if m_id:
            current_id = m_id.group(1).strip().strip("'\"")
            out.append(line)
            continue
        if current_id and current_id in updates:
            m_en = re.match(r"^(\s*enabled\s*:\s*)(true|false)(.*)$", line, re.IGNORECASE)
            if m_en:
                val_str = "true" if updates[current_id] else "false"
                out.append(f"{m_en.group(1)}{val_str}{m_en.group(3)}")
                current_id = None
                continue
        out.append(line)
    return "\n".join(out) + "\n"


# ------------------------------------------------------------------
# 各開源工具專屬轉接器
# ------------------------------------------------------------------
class BaseConfigAdapter:
    tool_id: str = ""
    game: str = ""
    title: str = ""

    def __init__(self, project_root: Path) -> None:
        self.project_root = project_root.resolve()

    @property
    def tool_dir(self) -> Path:
        return self.project_root / "tools" / self.tool_id

    def load(self) -> LoadedToolConfig:
        raise NotImplementedError

    def save(self, values: dict[str, Any]) -> None:
        raise NotImplementedError


class March7thConfigAdapter(BaseConfigAdapter):
    tool_id = "march7th"
    game = "崩壞：星穹鐵道"
    title = "三月七小助手"

    @property
    def config_path(self) -> Path:
        return self.tool_dir / "userdata" / "config.yaml"

    def load(self) -> LoadedToolConfig:
        path = self.config_path
        if not path.is_file():
            return LoadedToolConfig(
                tool_id=self.tool_id,
                game=self.game,
                title=self.title,
                config_files=[path],
                initialized=False,
                info_message="尚未產生 userdata\\config.yaml，請先切換為「開啟圖形介面」啟動一次完成初始化。",
            )

        kv = _read_yaml_kv(path.read_text(encoding="utf-8", errors="replace"))
        fields = [
            ConfigField("game_path", "星穹鐵道遊戲路徑 (StarRail.exe)", "path_exe", str(kv.get("game_path", "")), "基本設定"),
            ConfigField(
                "after_finish",
                "任務完成後動作",
                "select",
                str(kv.get("after_finish", "None")),
                "基本設定",
                options=("None", "Exit", "Shutdown", "Sleep", "Hibernate", "TurnOffDisplay"),
            ),
            ConfigField(
                "exit_app_after_success",
                "任務鏈完成後自動關閉小助手本體",
                "bool",
                bool(kv.get("exit_app_after_success", False)),
                "基本設定",
            ),
            ConfigField(
                "auto_exit_no_pause",
                "執行完成自動退出（不暫停視窗，建議排程連跑開啟）",
                "bool",
                not bool(kv.get("pause_after_success", True)),
                "基本設定",
            ),
            ConfigField("exit_after_failure", "執行失敗直接退出（不卡住佇列）", "bool", bool(kv.get("exit_after_failure", False)), "基本設定"),
            ConfigField("daily_enable", "每日實訓與清體力", "bool", bool(kv.get("daily_enable", True)), "日常任務開關"),
            ConfigField("reward_enable", "自動領取獎勵（總開關）", "bool", bool(kv.get("reward_enable", True)), "日常任務開關"),
            ConfigField("reward_dispatch_enable", "領取委託獎勵", "bool", bool(kv.get("reward_dispatch_enable", True)), "日常任務開關"),
            ConfigField("reward_mail_enable", "領取信箱郵件", "bool", bool(kv.get("reward_mail_enable", True)), "日常任務開關"),
            ConfigField("reward_quest_enable", "領取每日實訓獎勵", "bool", bool(kv.get("reward_quest_enable", True)), "日常任務開關"),
            ConfigField("reward_srpass_enable", "領取無名勳禮", "bool", bool(kv.get("reward_srpass_enable", True)), "日常任務開關"),
            ConfigField("echo_of_war_enable", "每週歷戰餘響（3 次）", "bool", bool(kv.get("echo_of_war_enable", False)), "日常任務開關"),
            ConfigField("universe_enable", "模擬／差分宇宙", "bool", bool(kv.get("universe_enable", False)), "日常任務開關"),
            ConfigField("fight_enable", "大世界鋤大地", "bool", bool(kv.get("fight_enable", False)), "日常任務開關"),
            ConfigField("forgottenhall_enable", "混沌回憶", "bool", bool(kv.get("forgottenhall_enable", False)), "日常任務開關"),
            ConfigField("purefiction_enable", "虛構敘事", "bool", bool(kv.get("purefiction_enable", False)), "日常任務開關"),
            ConfigField("apocalyptic_enable", "末日幻影", "bool", bool(kv.get("apocalyptic_enable", False)), "日常任務開關"),
        ]
        return LoadedToolConfig(
            tool_id=self.tool_id,
            game=self.game,
            title=self.title,
            config_files=[path],
            initialized=True,
            fields=fields,
            info_message="無損編輯 userdata\\config.yaml（保留所有原檔註解與進階欄位）。",
        )

    def save(self, values: dict[str, Any]) -> None:
        path = self.config_path
        if not path.is_file():
            raise RuntimeError("找不到三月七小助手的 userdata\\config.yaml。")
        mapped: dict[str, Any] = {}
        for k, v in values.items():
            if k == "auto_exit_no_pause":
                mapped["pause_after_success"] = not bool(v)
            else:
                mapped[k] = v
        raw = path.read_text(encoding="utf-8", errors="replace")
        updated = _update_yaml_kv_lossless(raw, mapped)
        _write_text_atomic(path, updated)


class OneDragonZZZConfigAdapter(BaseConfigAdapter):
    tool_id = "zzz_onedragon"
    game = "絕區零"
    title = "絕區零 OneDragon"

    _APP_LABELS: tuple[tuple[str, str], ...] = (
        ("daily_signin", "每日簽到"),
        ("random_play", "錄像店經營"),
        ("coffee", "喝咖啡領體力"),
        ("charge_plan", "體力計畫刷本"),
        ("engagement_reward", "每日活躍度獎勵"),
        ("city_fund", "麗都城募領獎"),
        ("ridu_weekly", "麗都週常任務"),
        ("notorious_hunt", "惡名狩獵"),
        ("lost_void", "迷失之地"),
        ("shiyu_defense", "式輿防衛戰"),
        ("drive_disc_dismantle", "驅動盤自動分解"),
        ("redemption_code", "自動兌換碼"),
    )

    @property
    def account_path(self) -> Path:
        return self.tool_dir / "config" / "01" / "game_account.yml"

    @property
    def group_path(self) -> Path:
        return self.tool_dir / "config" / "01" / "one_dragon" / "_group.yml"

    def load(self) -> LoadedToolConfig:
        acc = self.account_path
        grp = self.group_path
        if not acc.is_file() and not grp.is_file():
            return LoadedToolConfig(
                tool_id=self.tool_id,
                game=self.game,
                title=self.title,
                config_files=[acc, grp],
                initialized=False,
                info_message="尚未產生 config\\01\\ 設定檔，請先啟動一次 OneDragon 建立初始配置。",
            )

        fields: list[ConfigField] = []
        if acc.is_file():
            kv = _read_yaml_kv(acc.read_text(encoding="utf-8", errors="replace"))
            fields.append(
                ConfigField("game_path", "絕區零遊戲路徑 (ZenlessZoneZero.exe)", "path_exe", str(kv.get("game_path", "")), "基本設定")
            )
            fields.append(
                ConfigField(
                    "game_region",
                    "伺服器區服",
                    "select",
                    str(kv.get("game_region", "asia")),
                    "基本設定",
                    options=("asia", "cn", "os_usa", "os_euro", "os_cht"),
                )
            )

        if grp.is_file():
            enabled_map = _read_zzz_group_enabled(grp.read_text(encoding="utf-8", errors="replace"))
            for app_id, label in self._APP_LABELS:
                if app_id in enabled_map:
                    fields.append(ConfigField(f"app:{app_id}", label, "bool", enabled_map[app_id], "日常任務開關"))

        return LoadedToolConfig(
            tool_id=self.tool_id,
            game=self.game,
            title=self.title,
            config_files=[p for p in (acc, grp) if p.is_file()],
            initialized=True,
            fields=fields,
            info_message="同步編輯帳號 01 的 game_account.yml 與一條龍 _group.yml。",
        )

    def save(self, values: dict[str, Any]) -> None:
        acc_updates: dict[str, Any] = {}
        grp_updates: dict[str, bool] = {}
        for k, v in values.items():
            if k.startswith("app:"):
                grp_updates[k[4:]] = bool(v)
            else:
                acc_updates[k] = v

        if acc_updates and self.account_path.is_file():
            raw = self.account_path.read_text(encoding="utf-8", errors="replace")
            _write_text_atomic(self.account_path, _update_yaml_kv_lossless(raw, acc_updates))
        if grp_updates and self.group_path.is_file():
            raw = self.group_path.read_text(encoding="utf-8", errors="replace")
            _write_text_atomic(self.group_path, _update_zzz_group_enabled(raw, grp_updates))


class MaaEndConfigAdapter(BaseConfigAdapter):
    tool_id = "maa_end"
    game = "明日方舟：終末地"
    title = "MaaEnd 終末地小助手"

    _TASK_LABELS: dict[str, str] = {
        "__MXU_PRETASK__LaunchGamePC": "自動啟動終末地 PC 端",
        "VisitFriends": "拜訪好友",
        "GiftOperator": "幹員送禮",
        "DijiangRewards": "帝江號領取獎勵",
        "SellProduct": "出售商品",
        "AutoStockStaple": "自動進貨補庫",
        "AutoEcoFarm": "自動生態農田",
        "ResourceRecycleStation": "資源回收站",
        "AutoCollect": "自動採集",
        "AutoStockpile": "自動囤積物資",
        "AutoSell": "自動售出",
        "EnvironmentMonitoring": "環境監測",
        "TrialOfSwordmancy": "劍術試煉",
        "ProtocolSpace": "協議空間清體力",
        "AutoEssence": "自動刷取基質",
        "DeliveryJobs": "配送委託任務",
        "CreditShoppingN2": "信用商店採購",
        "DailyRewards": "領取每日獎勵",
        "CloseGamePC": "任務完成自動關閉遊戲",
    }

    @property
    def config_path(self) -> Path:
        return self.tool_dir / "config" / "mxu-MaaEnd.json"

    def load(self) -> LoadedToolConfig:
        data = _read_json_safe(self.config_path)
        if data is None or not data.get("instances"):
            return LoadedToolConfig(
                tool_id=self.tool_id,
                game=self.game,
                title=self.title,
                config_files=[self.config_path],
                initialized=False,
                info_message="尚未產生 config\\mxu-MaaEnd.json，請先啟動一次 MaaEnd 建立預設實例。",
            )

        inst = data["instances"][0]
        inst_name = str(inst.get("name", "全套日常"))
        resource_name = str(inst.get("resourceName", "官服"))

        fields: list[ConfigField] = [
            ConfigField(
                "resourceName",
                f"實例「{inst_name}」伺服器資源",
                "select",
                resource_name,
                "基本設定",
                options=("官服", "B服", "國際服") if resource_name in ("官服", "B服", "國際服") else (resource_name, "官服", "B服", "國際服"),
            ),
        ]

        for task in inst.get("tasks", []):
            tname = str(task.get("taskName", ""))
            if not tname or tname in {"__MXU_PRETASK__LaunchGamePlayCover", "__MXU_PRETASK__LaunchCloudWeb"}:
                continue
            label = self._TASK_LABELS.get(tname, tname)
            fields.append(ConfigField(f"task:{tname}", label, "bool", bool(task.get("enabled", False)), "日常任務開關"))

        return LoadedToolConfig(
            tool_id=self.tool_id,
            game=self.game,
            title=self.title,
            config_files=[self.config_path],
            initialized=True,
            fields=fields,
            info_message=f"正在管理 MaaEnd 首個實例「{inst_name}」的各項自動任務開關。",
        )

    def save(self, values: dict[str, Any]) -> None:
        data = _read_json_safe(self.config_path)
        if data is None or not data.get("instances"):
            raise RuntimeError("找不到 MaaEnd 設定檔 config\\mxu-MaaEnd.json。")

        inst = data["instances"][0]
        controller = str(inst.get("controllerName", "Win32-Front"))
        if "resourceName" in values:
            inst["resourceName"] = str(values["resourceName"])

        for task in inst.get("tasks", []):
            tname = str(task.get("taskName", ""))
            key = f"task:{tname}"
            if key in values:
                val = bool(values[key])
                task["enabled"] = val
                ebc = task.get("enabledByController")
                if isinstance(ebc, dict):
                    ebc[controller] = val

        _write_json_atomic(self.config_path, data)


class OkScriptConfigAdapter(BaseConfigAdapter):
    """通用 ok-script 轉接器（適用於 ok-nte 與 ok-ww）。"""

    def __init__(self, project_root: Path, tool_id: str, game: str, title: str, config_rel_dir: str, exe_hint: str) -> None:
        super().__init__(project_root)
        self.tool_id = tool_id
        self.game = game
        self.title = title
        self.config_rel_dir = config_rel_dir
        self.exe_hint = exe_hint

    @property
    def configs_dir(self) -> Path:
        return self.tool_dir / self.config_rel_dir

    @property
    def basic_path(self) -> Path:
        return self.configs_dir / "Basic Options.json"

    @property
    def devices_path(self) -> Path:
        return self.configs_dir / "devices.json"

    def load(self) -> LoadedToolConfig:
        try:
            basic = _read_json_strict(self.basic_path)
            devices = _read_json_strict(self.devices_path)
        except (ConfigFileError, OSError) as exc:
            return LoadedToolConfig(
                tool_id=self.tool_id,
                game=self.game,
                title=self.title,
                config_files=[self.basic_path, self.devices_path],
                initialized=False,
                info_message=f"無法讀取 ok-script 設定檔，已停止編輯以保護原檔：{exc}",
            )
        if basic is None and devices is None:
            return LoadedToolConfig(
                tool_id=self.tool_id,
                game=self.game,
                title=self.title,
                config_files=[self.basic_path, self.devices_path],
                initialized=False,
                info_message="尚未產生 configs\\Basic Options.json，請先切換為「開啟設定介面」啟動一次建立初始設定。",
            )

        basic = basic or {}
        devices = devices or {}
        fields = [
            ConfigField("pc_full_path", f"遊戲執行檔路徑 ({self.exe_hint})", "path_exe", str(devices.get("pc_full_path", "")), "基本設定"),
            ConfigField("Start/Stop", "啟動 / 停止熱鍵", "text", str(basic.get("Start/Stop", "F9")), "基本設定"),
            ConfigField("Auto Start Game When App Starts", "開啟工具時自動啟動遊戲", "bool", bool(basic.get("Auto Start Game When App Starts", False)), "日常任務開關"),
            ConfigField("Exit App when Game Exits", "遊戲結束時自動關閉工具", "bool", bool(basic.get("Exit App when Game Exits", False)), "日常任務開關"),
            ConfigField("Auto Resize Game Window", "自動調整遊戲視窗解析度", "bool", bool(basic.get("Auto Resize Game Window", True)), "日常任務開關"),
            ConfigField("Mute Game while in Background", "背景掛機時自動靜音遊戲", "bool", bool(basic.get("Mute Game while in Background", False)), "日常任務開關"),
            ConfigField("Kill Launcher After Start", "啟動遊戲後自動關閉啟動器", "bool", bool(basic.get("Kill Launcher After Start", True)), "日常任務開關"),
            ConfigField("Launch with DX11", "強制以 DX11 模式啟動遊戲", "bool", bool(basic.get("Launch with DX11", False)), "日常任務開關"),
        ]
        return LoadedToolConfig(
            tool_id=self.tool_id,
            game=self.game,
            title=self.title,
            config_files=[p for p in (self.basic_path, self.devices_path) if p.is_file()],
            initialized=True,
            fields=fields,
            info_message="同步編輯 ok-script 的 Basic Options.json 與 devices.json。",
        )

    def save(self, values: dict[str, Any]) -> None:
        self.configs_dir.mkdir(parents=True, exist_ok=True)
        # 各檔案僅在需要寫入時讀取並驗證；無法解析即拋出，不以空設定取代原檔。
        if "pc_full_path" in values:
            devices = _read_json_strict(self.devices_path)
            if devices is None:
                devices = {
                    "preferred": "",
                    "pc_full_path": "",
                    "capture": "windows",
                    "selected_exe": "",
                    "selected_hwnd": 0,
                    "interaction": "",
                }
            devices["pc_full_path"] = str(values["pc_full_path"])
            _write_json_atomic(self.devices_path, devices)

        basic_updates = {k: v for k, v in values.items() if k != "pc_full_path"}
        if basic_updates:
            basic = _read_json_strict(self.basic_path)
            if basic is None:
                basic = {}
            basic.update(basic_updates)
            _write_json_atomic(self.basic_path, basic)


class BetterGIConfigAdapter(BaseConfigAdapter):
    tool_id = "bettergi"
    game = "原神"
    title = "BetterGI (原神)"

    @property
    def config_path(self) -> Path:
        return self.tool_dir / "User" / "config.json"

    def load(self) -> LoadedToolConfig:
        data = _read_json_safe(self.config_path)
        if data is None:
            return LoadedToolConfig(
                tool_id=self.tool_id,
                game=self.game,
                title=self.title,
                config_files=[self.config_path],
                initialized=False,
                info_message="BetterGI 尚未產生 User\\config.json，請先點擊下方「開啟原工具首次初始化」啟動一次後，即可在此統一編輯設定。",
            )

        start_cfg = data.get("GenshinStartConfig") or {}
        pick_cfg = data.get("AutoPickConfig") or {}
        skip_cfg = data.get("AutoSkipConfig") or {}
        cook_cfg = data.get("AutoCookConfig") or {}
        fish_cfg = data.get("AutoFishingConfig") or {}

        fields = [
            ConfigField("GenshinStartConfig.InstallPath", "原神遊戲路徑 (YuanShen.exe / GenshinImpact.exe)", "path_exe", str(start_cfg.get("InstallPath", "")), "基本設定"),
            ConfigField("GenshinStartConfig.LinkedStartEnabled", "啟動 BetterGI 時聯動啟動原神", "bool", bool(start_cfg.get("LinkedStartEnabled", False)), "基本設定"),
            ConfigField("GenshinStartConfig.AutoEnterGameEnabled", "自動點擊開門進入遊戲", "bool", bool(start_cfg.get("AutoEnterGameEnabled", True)), "基本設定"),
            ConfigField("AutoPickConfig.Enabled", "自動拾取物品", "bool", bool(pick_cfg.get("Enabled", True)), "日常任務開關"),
            ConfigField("AutoSkipConfig.Enabled", "自動跳過劇情對話", "bool", bool(skip_cfg.get("Enabled", True)), "日常任務開關"),
            ConfigField("AutoCookConfig.Enabled", "自動烹飪輔助", "bool", bool(cook_cfg.get("Enabled", False)), "日常任務開關"),
            ConfigField("AutoFishingConfig.Enabled", "自動釣魚輔助", "bool", bool(fish_cfg.get("Enabled", False)), "日常任務開關"),
        ]
        return LoadedToolConfig(
            tool_id=self.tool_id,
            game=self.game,
            title=self.title,
            config_files=[self.config_path],
            initialized=True,
            fields=fields,
            info_message="直接編輯 BetterGI 的 User\\config.json（完整保留其他進階模組參數）。",
        )

    def save(self, values: dict[str, Any]) -> None:
        data = _read_json_safe(self.config_path)
        if data is None:
            raise RuntimeError("尚未找到 User\\config.json，請先啟動一次 BetterGI 初始化。")

        for dotted_key, val in values.items():
            if "." in dotted_key:
                sec, sub = dotted_key.split(".", 1)
                if not isinstance(data.get(sec), dict):
                    data[sec] = {}
                data[sec][sub] = val
            else:
                data[dotted_key] = val
        _write_json_atomic(self.config_path, data)


def build_all_adapters(project_root: Path) -> list[BaseConfigAdapter]:
    """回傳六款已整合二遊工具的設定轉接器清單。"""
    return [
        BetterGIConfigAdapter(project_root),
        March7thConfigAdapter(project_root),
        MaaEndConfigAdapter(project_root),
        OneDragonZZZConfigAdapter(project_root),
        OkScriptConfigAdapter(
            project_root,
            tool_id="ok_ww",
            game="鳴潮",
            title="ok-ww (鳴潮)",
            config_rel_dir=str(Path("data") / "apps" / "ok-ww" / "working" / "configs"),
            exe_hint="Wuthering Waves.exe",
        ),
        OkScriptConfigAdapter(
            project_root,
            tool_id="ok_nte",
            game="異環 NTE",
            title="ok-nte (異環)",
            config_rel_dir="configs",
            exe_hint="NTE.exe",
        ),
    ]
