"""Command-line entry point for the computer-side foundation."""

from __future__ import annotations

import argparse
import os
import re
import signal
import sys
import threading
from collections.abc import Sequence
from pathlib import Path

from . import __version__
from .adb import AdbError, describe_state, find_adb, list_adb_devices
from .doctor import DoctorReport, doctor
from .geometry import PixelSize
from .i18n import t
from .paths import Paths
from .selftest import (
    DEFAULT_SELFTEST_SIZES,
    OcrCaseResult,
    SelfTestError,
    run_selftest,
)

_STATUS_LABEL = {
    "ok": "通过",
    "warn": "提示",
    "fail": "失败",
}


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="shizuku-wizard",
        description="ShizukuWizard 自动阅读向导 — 电脑端基础工具（只读自检；不会操作游戏）",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("doctor", help="检查电脑端运行环境（只读；不会点击手机）")

    device_parser = subparsers.add_parser("device", help="只读查看安卓设备连接")
    device_sub = device_parser.add_subparsers(dest="device_command")
    device_sub.add_parser("list", help="列出 ADB 设备（只读）")

    selftest_parser = subparsers.add_parser(
        "self-test",
        help="用合成的日文画面验证真实 OCR 识别（不连接手机）",
    )
    selftest_parser.add_argument(
        "--size",
        action="append",
        metavar="宽x高",
        help="测试画面尺寸，可重复；默认 1280x720 和 1600x900",
    )
    selftest_parser.add_argument("--font", help="日文字体文件路径（通常无需指定）")

    run_parser = subparsers.add_parser(
        "run",
        help="从游戏主页或已知剧情/活动界面出发，按选定目标正常阅读活动剧情",
    )
    run_parser.add_argument("--address", help="手机无线调试地址 IP:端口；不填则自动查找唯一的已配对设备")
    run_parser.add_argument(
        "--mode",
        choices=["all", "events", "chapters"],
        help="all=一直读到没有可读内容；events=读完指定场数；chapters=读完指定章数",
    )
    run_parser.add_argument(
        "--count",
        type=int,
        default=0,
        help="配合 --mode events/chapters 使用的正整数；--mode all 不需要",
    )
    run_parser.add_argument(
        "--max-taps-per-read",
        type=int,
        default=0,
        help="单次连续阅读最多点按次数（默认 0 不限制）；这是安全上限，不是用户主动停止，不使用 SKIP",
    )
    run_parser.add_argument(
        "--max-minutes",
        type=float,
        default=0.0,
        help="运行时间上限（分钟）；0 表示不限。这是安全上限，不使用 SKIP",
    )
    run_parser.add_argument(
        "--stop-file",
        help="出现这个文件视为用户主动停止；若正在剧情中，会用游戏内 SKIP 结束当前章并尝试回主页",
    )
    run_parser.add_argument(
        "--bark-key",
        help="可选 Bark 推送 Key 或完整 URL；不填时自动读取本机 work/notify.json 或环境变量",
    )
    run_parser.add_argument(
        "--dim-screen",
        action="store_true",
        help="开始阅读时自动将手机屏幕亮度调至最低（防 OLED 烧屏），退出时自动恢复原亮度",
    )
    run_parser.add_argument(
        "--managed-timeout",
        action="store_true",
        help="由上层控制台统一管理息屏时间恢复（内部选项）",
    )
    run_parser.add_argument(
        "--min-battery",
        type=int,
        default=15,
        help="低电量保护阈值（百分比，默认 15；未充电且电量不高于该值时安全回主页停机，0 表示关闭）",
    )
    run_parser.add_argument(
        "--sleep-on-complete",
        action="store_true",
        help="任务正常完成或低电量停机后，自动返回手机桌面并息屏锁屏（适合睡前挂机）",
    )

    notify_parser = subparsers.add_parser(
        "notify-test",
        help="发送一条 Bark 测试通知，验证推送配置是否可用",
    )
    notify_parser.add_argument("--bark-key", help="可选覆盖本机配置的 Bark Key 或完整 URL")

    subparsers.add_parser(
        "gui",
        help="启动纯原生 Material You 桌面端界面（零浏览器内核）",
    )
    api_parser = subparsers.add_parser(
        "api",
        help="启动仅本机访问的 JSON/SSE 后端接口服务（供 GUI 前端调用）",
    )
    api_parser.add_argument(
        "--port", type=int, default=18765, help="监听端口（默认 18765，仅绑定 127.0.0.1）"
    )
    return parser


def _print_doctor(report: DoctorReport) -> None:
    for check in report.checks:
        label = _STATUS_LABEL.get(check.status, check.status)
        print(f"[{label}] {check.name}: {check.detail}")
        if check.hint and check.status != "ok":
            print(f"      提示：{check.hint}")
    print()
    if report.ok:
        print("结论：电脑端环境检查通过。下一步可运行 self-test 验证文字识别。")
    else:
        print("结论：电脑端环境检查未通过，请先按上面的“失败”提示处理。")


def _cmd_doctor(layout: Paths) -> int:
    print(f"shizuku-wizard {__version__} 电脑端体检（只读）")
    print("=" * 62)
    report = doctor(layout)
    _print_doctor(report)
    return 0 if report.ok else 1


def _cmd_device_list(layout: Paths) -> int:
    adb_path = find_adb(layout)
    if adb_path is None:
        print("找不到 ADB 可执行文件。请在引导向导中一键下载，或运行 scripts/setup_tools.ps1。", file=sys.stderr)
        return 1
    try:
        devices = list_adb_devices(adb_path)
    except AdbError as exc:
        print(f"读取设备列表失败：{exc}", file=sys.stderr)
        return 1
    if not devices:
        print("当前没有检测到安卓设备。")
        print("需要做真机测试时：插好 USB 线、打开手机“USB 调试”，再回来查看。")
        return 0
    print(f"检测到 {len(devices)} 台安卓设备：")
    for device in devices:
        model = f"（{device.model}）" if device.model else ""
        print(f"  - {device.serial}{model}: {describe_state(device.state)}")
    return 0


def _parse_sizes(raw_sizes: Sequence[str] | None) -> list[PixelSize]:
    if not raw_sizes:
        return list(DEFAULT_SELFTEST_SIZES)
    return [PixelSize.from_text(raw) for raw in raw_sizes]


def _print_selftest(results: Sequence[OcrCaseResult]) -> None:
    for item in results:
        label = "通过" if item.passed else "失败"
        size = f"{item.size.width}x{item.size.height}"
        if item.passed:
            recognized = "、".join(
                f"{text}({score:.3f})" for text, score in zip(item.recognized, item.scores, strict=False)
            )
            print(f"[{label}] {size}: {recognized}")
        else:
            print(f"[{label}] {size}: {item.error or '未知错误'}")
        if item.screenshot:
            print(f"       合成测试图已保存：{item.screenshot}")


def _cmd_selftest(layout: Paths, raw_sizes: Sequence[str] | None, font: str | None) -> int:
    try:
        sizes = _parse_sizes(raw_sizes)
    except ValueError as exc:
        print(f"尺寸参数错误：{exc}", file=sys.stderr)
        return 2
    print(f"shizuku-wizard {__version__} OCR 自检（合成图，不连接手机）")
    print("=" * 62)
    try:
        results = run_selftest(layout, sizes=sizes, font_path=font)
    except SelfTestError as exc:
        print(f"[失败] 无法运行自检：{exc}", file=sys.stderr)
        return 1
    _print_selftest(results)
    passed = bool(results) and all(item.passed for item in results)
    print()
    if passed:
        print(
            f"结论：OCR 自检全部通过（{len(results)} 种画面尺寸）。"
            "这证明电脑端识别可用，且没有写死 1600x900。"
        )
        return 0
    print("结论：OCR 自检未通过，请查看上面的失败原因。")
    return 1


def _resolve_wireless_address(layout: Paths, explicit: str | None) -> str:
    address = explicit or os.environ.get("ShizukuWizard_STORY_AUTO_ADB_ADDRESS")
    if address:
        return address.strip()
    from .device_io import wireless_services

    services = wireless_services(layout)
    addresses = sorted({item.address for item in services})
    if len(addresses) == 1:
        print(f"自动发现手机无线调试地址：{addresses[0]}")
        return addresses[0]
    if len(addresses) > 1:
        raise RuntimeError("发现多个无线调试地址，请用 --address 指定：" + "、".join(addresses))

    adb_path = find_adb(layout)
    if adb_path is not None:
        try:
            usb_online = [d.serial for d in list_adb_devices(adb_path) if d.state == "device"]
        except AdbError:
            usb_online = []
        if len(usb_online) == 1:
            print(f"自动发现已授权 ADB 设备：{usb_online[0]}")
            return usb_online[0]
        if len(usb_online) > 1:
            raise RuntimeError("发现多台已连接 ADB 设备，请用 --address 指定：" + "、".join(usb_online))

    raise RuntimeError(
        "没有自动发现无线或 USB 调试设备。请先在手机上打开“无线调试”或连接 USB 数据线，"
        "或运行 `device list`；也可以用 --address 指定设备。"
    )


def _cmd_run(layout: Paths, args: argparse.Namespace) -> int:
    from .device_io import AdbClient, DeviceError
    from .instance_lock import InstanceAlreadyRunningError, SingleInstanceLock
    from .notify import notify_problem, notify_run_summary
    from .ocr_runtime import OcrRuntimeError
    from .reading_task import (
        TASK_STATE_FILENAME,
        GoalMode,
        ReadingGoal,
        ReadingTaskError,
    )
    from .story_runner import StoryAutomation, StoryAutomationError

    if args.max_taps_per_read < 0 or args.max_minutes < 0:
        print("参数必须为非负数。", file=sys.stderr)
        return 2
    try:
        if args.mode is None:
            print(
                "请用 --mode 选择目标：all（一直读到没有可读内容）、"
                "events（读完 N 个活动）或 chapters（读完 N 个章节）。",
                file=sys.stderr,
            )
            return 2
        if args.mode == "all":
            if args.count != 0:
                print("--mode all 不需要 --count。", file=sys.stderr)
                return 2
            goal = ReadingGoal(mode=GoalMode.ALL)
        else:
            if args.count <= 0:
                print("--mode events／chapters 必须同时给出大于 0 的 --count。", file=sys.stderr)
                return 2
            goal = ReadingGoal(mode=GoalMode(args.mode), count=args.count)
    except ReadingTaskError as exc:
        print(f"无法确定任务目标：{exc}", file=sys.stderr)
        return 2
    bark_key: str | None = getattr(args, "bark_key", None)
    try:
        address = _resolve_wireless_address(layout, args.address)
    except Exception as exc:  # noqa: BLE001 - print a friendly error and exit cleanly
        print(f"无法确定手机地址：{exc}", file=sys.stderr)
        notify_problem(
            layout.work,
            title=t("notify.connect_fail_title"),
            body=t("notify.connect_fail_body", goal=goal.label, reason=exc),
            explicit_key=bark_key,
        )
        return 1
    if not address:
        print("手机地址为空。", file=sys.stderr)
        return 2
    client = AdbClient(layout, address)
    manual_stop = threading.Event()
    previous_handler: object | None = None
    handler_installed = False

    def request_graceful_stop(signum: int, _frame: object) -> None:
        if manual_stop.is_set():
            # A second Ctrl+C is an immediate escape hatch for a stuck cleanup.
            raise KeyboardInterrupt
        print(f"\n{t('summary.stop_signal_received')}", flush=True)
        manual_stop.set()

    try:
        previous_handler = signal.getsignal(signal.SIGINT)
        signal.signal(signal.SIGINT, request_graceful_stop)
        handler_installed = True
    except ValueError:
        # Tests and embedding callers may run off the main thread.
        pass
    try:
        dev_id_env = os.environ.get("SHIZUKU_WIZARD_DEVICE_ID", "").strip()
        safe_dev_tag = re.sub(r"[^A-Za-z0-9_.-]+", "_", dev_id_env).strip("_") if dev_id_env else ""
        safe_lock_id = safe_dev_tag or re.sub(r"[^A-Za-z0-9_.-]+", "_", address)
        scoped_task_path = (
            layout.work / f"reading_task_{safe_dev_tag}.json"
            if safe_dev_tag
            else None
        )
        with SingleInstanceLock(layout.work / f"runner_{safe_lock_id}.lock"):
            automation = StoryAutomation(
                layout,
                client,
                max_taps_per_read=args.max_taps_per_read,
                max_minutes=args.max_minutes,
                stop_file=Path(args.stop_file).expanduser() if args.stop_file else None,
                manual_stop=manual_stop,
                task_path=scoped_task_path,
                bark_key=bark_key,
                dim_screen=bool(args.dim_screen),
                manage_timeout=not bool(args.managed_timeout),
                min_battery_percent=int(args.min_battery),
                sleep_on_complete=bool(args.sleep_on_complete),
            )
            result = automation.run(goal)
    except KeyboardInterrupt:
        print(f"\n{t('summary.force_interrupted')}", file=sys.stderr)
        return 130
    except (
        DeviceError,
        InstanceAlreadyRunningError,
        OcrRuntimeError,
        ReadingTaskError,
        StoryAutomationError,
    ) as exc:
        print(f"\n{t('summary.safe_stopped', reason=exc)}", file=sys.stderr)
        notify_problem(
            layout.work,
            title=t("notify.safe_stop_title"),
            body=t("notify.safe_stop_body", goal=goal.label, reason=exc),
            explicit_key=bark_key,
        )
        return 1
    except Exception as exc:  # noqa: BLE001 - ensure unexpected crashes still alert via Bark
        reason = f"{type(exc).__name__}: {exc}"
        print(f"\n{t('summary.safe_stopped', reason=reason)}", file=sys.stderr)
        notify_problem(
            layout.work,
            title=t("notify.unexpected_crash_title"),
            body=t("notify.unexpected_crash_body", goal=goal.label, reason=reason),
            explicit_key=bark_key,
        )
        return 1
    finally:
        if handler_installed and previous_handler is not None:
            signal.signal(signal.SIGINT, previous_handler)

    if goal.mode is GoalMode.CHAPTERS:
        print(
            t(
                "summary.record_chapters",
                goal=goal.label,
                chapters=result.completed_chapters,
                events=result.completed_events,
                partial=result.partial_events,
            )
        )
    else:
        partial_suffix = (
            t("summary.record_partial_suffix", partial=result.partial_events)
            if result.partial_events > 0
            else ""
        )
        print(
            t(
                "summary.record_events",
                goal=goal.label,
                events=result.completed_events,
                partial_suffix=partial_suffix,
            )
        )
    if result.stop_reason == "goal_reached":
        print(t("summary.result_goal_reached"))
    elif result.stop_reason == "no_available_content":
        if goal.mode is GoalMode.ALL:
            print(t("summary.result_no_content_all"))
        else:
            print(t("summary.result_no_content_partial", goal=goal.label))
    elif result.stop_reason == "low_battery":
        print(t("summary.result_low_battery"))
    elif result.stop_reason == "user_stopped":
        if result.skipped_current_chapter:
            print(t("summary.result_user_stop_skipped"))
        elif result.at_home:
            print(t("summary.result_user_stop_clean"))
        else:
            print(t("summary.result_user_stop_unverified"))
    elif result.stop_reason == "safety_limit":
        print(t("summary.result_safety_limit"))
    elif result.stop_reason == "target_not_confirmed":
        print(t("summary.result_unconfirmed_read"))
    else:
        print(t("summary.result_other", reason=result.stop_reason))
    if not result.at_home and result.stop_reason not in {"safety_limit"}:
        print(t("summary.warn_not_at_home"), file=sys.stderr)
    if result.battery_text:
        print(t("summary.device_status", battery=result.battery_text))
    if result.slept_after_finish:
        print(t("summary.sleep_after_finish"))
    print(t("summary.saved_locations", task_file=TASK_STATE_FILENAME))
    notify_run_summary(
        layout.work,
        stop_reason=result.stop_reason,
        goal_label=goal.label,
        goal_mode=str(goal.mode),
        goal_count=goal.count,
        completed_events=result.completed_events,
        completed_chapters=result.completed_chapters,
        at_home=result.at_home,
        skipped_current_chapter=result.skipped_current_chapter,
        partial_events=result.partial_events,
        completion_rate=result.completion_rate,
        battery_text=result.battery_text,
        slept_after_finish=result.slept_after_finish,
        explicit_key=bark_key,
    )
    if result.stop_reason in {"goal_reached", "no_available_content"} and result.at_home:
        return 0
    if result.stop_reason == "user_stopped":
        return 130
    return 1


def _cmd_notify_test(layout: Paths, args: argparse.Namespace) -> int:
    from .notify import load_bark_config, send_bark_notification

    cfg = load_bark_config(layout.work, explicit_key=getattr(args, "bark_key", None))
    if cfg is None:
        print("未找到 Bark 配置，请在 work/notify.json 中填写 bark_key 或传入 --bark-key。", file=sys.stderr)
        return 1
    ok, detail = send_bark_notification(
        cfg,
        title="ShizukuWizard测试通知",
        body="Bark 推送通道正常，后续遇到异常停机时将自动通知你。",
    )
    if ok:
        print("Bark 测试通知发送成功。")
        return 0
    print(f"Bark 测试通知发送失败：{detail}", file=sys.stderr)
    return 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    layout = Paths.discover()

    if args.command == "doctor":
        return _cmd_doctor(layout)
    if args.command == "self-test":
        return _cmd_selftest(layout, args.size, args.font)
    if args.command == "run":
        return _cmd_run(layout, args)
    if args.command == "notify-test":
        return _cmd_notify_test(layout, args)
    if args.command == "gui":
        from .gui import launch_gui

        return launch_gui()
    if args.command == "api":
        from .backend import AppBackend
        from .web_api import serve_local_api

        backend = AppBackend(layout)
        return serve_local_api(backend, port=int(args.port))
    if args.command == "device":
        if args.device_command == "list":
            return _cmd_device_list(layout)
        parser.parse_args(["device", "--help"])
        return 0
    parser.print_help()
    return 0
