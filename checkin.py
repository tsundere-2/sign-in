#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""每日全自动签到统一入口：TRAE CN / WorkBuddy / 商汤小浣熊。

用 pythonw.exe 运行即可完全隐形（无控制台窗口）：
    pythonw.exe "D:\\qiandao\\sign in\\checkin.py"

也可用 python 运行观察日志：
    python "D:\\qiandao\\sign in\\checkin.py" --force
"""
import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
LOGDIR = os.path.join(BASE, "logs")
STATE = os.path.join(BASE, "state.json")
CDP_MJS = os.path.join(BASE, "cdp.mjs")
SLIDE_MJS = os.path.join(BASE, "slide.mjs")
os.makedirs(LOGDIR, exist_ok=True)

# ---------------------------------------------------------------- 日志 / 状态

def log(msg):
    line = f"{dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    try:
        with open(os.path.join(LOGDIR, "checkin.log"), "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass
    try:
        if sys.stdout is not None:
            print(line, flush=True)
    except Exception:
        pass


def load_state():
    try:
        with open(STATE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(state):
    try:
        with open(STATE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
    except Exception as e:
        log(f"[state] 保存失败: {e}")


def today():
    return dt.date.today().strftime("%Y-%m-%d")


SUCCESS_KEYS = ("raccoon=", "workbuddy=", "trae=")


def run_succeeded_today():
    """今天是否已经完整地成功运行过一次（三平台全完成，无失败、无 skip）。

    以 state.json 的 last_success 为主；若状态文件缺失，回退解析当日日志里
    「本次完成：… 失败 0」且三个平台全部出现在结果中的记录。
    """
    st = load_state()
    if st.get("last_success") == today():
        return True
    logpath = os.path.join(LOGDIR, "checkin.log")
    if not os.path.isfile(logpath):
        return False
    day = today()
    try:
        with open(logpath, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if not line.startswith(day + " "):
                    continue
                if "本次完成" not in line:
                    continue
                if "失败 0" not in line or "=skip" in line:
                    continue
                if all(k in line for k in SUCCESS_KEYS):
                    return True
    except Exception:
        pass
    return False


def list_processes():
    """pid -> image name（中文 Windows 需 mbcs 解码）。"""
    try:
        out = subprocess.check_output(["tasklist", "/FO", "CSV", "/NH"],
                                      encoding="mbcs", errors="replace")
    except Exception:
        return {}
    m = {}
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) >= 2:
            try:
                m[int(parts[1])] = parts[0]
            except ValueError:
                pass
    return m


def proc_running(substr):
    pmap = list_processes()
    return any(substr.lower() in name.lower() for name in pmap.values())


def kill_proc(image):
    try:
        r = subprocess.run(["taskkill", "/IM", image, "/F", "/T"],
                           capture_output=True, timeout=20)
        if r.returncode != 0:
            log(f"[kill] taskkill {image} 返回码 {r.returncode}")
    except Exception as e:
        log(f"[kill] taskkill {image} 异常: {e}")


def launch(exe, args=None, cwd=None, env=None):
    cmd = [exe] + (args or [])
    return subprocess.Popen(cmd, cwd=cwd or os.path.dirname(exe), env=env)


def wait_port(port, timeout=60, interval=1.0):
    end = time.time() + timeout
    while time.time() < end:
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=1).read()
            return True
        except Exception:
            time.sleep(interval)
    return False


# ---------------------------------------------------------------- 网络检测

def network_ok(timeout=4):
    """真正发起 HTTP(S) 请求并校验响应内容，确认网络确实可用（而非仅 TCP 连通）。"""
    probes = [
        # 微软官方连通性探测文本，返回 200 且正文为固定内容才算可用
        ("http://www.msftconnecttest.com/connecttest.txt", b"Microsoft Connect Test"),
        # 国内可达站点，返回 200 即算可用
        ("https://www.baidu.com/", None),
        ("https://www.qq.com/", None),
    ]
    for url, expect in probes:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read(1024)
                if r.status == 200 and (expect is None or expect in body):
                    return True
        except Exception:
            continue
    return False


def wait_network(timeout=180, interval=5):
    """轮询等待可用网络（登录/睡眠唤醒后网络可能尚未就绪），超时返回 False。"""
    if network_ok():
        return True
    log("网络不可用，等待网络连接…")
    end = time.time() + timeout
    while time.time() < end:
        time.sleep(interval)
        if network_ok():
            log("网络已可用")
            return True
    log(f"等待 {timeout}s 后仍无可用网络")
    return False


# ---------------------------------------------------------------- CDP（node 原生 WebSocket）

def cdp_eval(expr, port, timeout=25):
    r = subprocess.run(["node", CDP_MJS, expr, str(port), ""],
                       capture_output=True, text=True, timeout=timeout, cwd=BASE)
    return r.stdout.strip(), r.returncode


def cdp_poll(port, js, expect, timeout=40, interval=1.0):
    """轮询 CDP，直到返回 expect 集合中的某个值。返回 (最终输出, 是否命中)。"""
    end = time.time() + timeout
    last = ""
    while time.time() < end:
        try:
            out, _ = cdp_eval(js, port)
        except Exception:
            out = ""  # 单次 evaluate 超时视为页面未就绪，继续轮询
        last = out
        if out in expect:
            return out, True
        time.sleep(interval)
    return last, False


# ---------------------------------------------------------------- 各平台流程

def do_raccoon(force):
    """小浣熊每日积分：首页侧边栏「今日积分待领取」卡片上直接点「领取积分」。
    领取会弹出阿里云滑块验证码（请按住滑块拖动到最右边），用 slide.mjs 模拟拖动通过。"""
    key = "raccoon"
    exe = r"D:\raccoon\raccoon-ai\商汤小浣熊.exe"
    img = "商汤小浣熊.exe"
    port = 9224
    st = load_state()
    if not force and st.get(key) == today():
        log("[小浣熊] 今日已完成，跳过")
        return "already"
    if not os.path.isfile(exe):
        log(f"[小浣熊] 未找到 {exe}")
        return "failed"
    was_running = proc_running(img)
    try:
        if not was_running:
            log("[小浣熊] 启动（--remote-debugging-port）...")
            launch(exe, ["--remote-debugging-port=" + str(port)])
            if not wait_port(port, 150):
                log("[小浣熊] CDP 端口未就绪")
                return "failed"
        elif not wait_port(port, 10):
            # 已在运行但未开 CDP 端口（手动/自启动），单实例会忽略后续 launch 的调试参数，
            # 必须杀掉后带端口重启才能控制。
            log("[小浣熊] 已运行但 CDP 端口未开启，重启以启用调试端口")
            kill_proc(img)
            time.sleep(2)
            launch(exe, ["--remote-debugging-port=" + str(port)])
            was_running = False
            if not wait_port(port, 150):
                log("[小浣熊] CDP 端口未就绪")
                return "failed"

        claim_js = (
            "(()=>{const b=[...document.querySelectorAll('button')]"
            ".find(x=>(x.textContent||'').trim()==='领取积分');"
            "if(!b)return 'NO_BTN';b.click();return 'CLICKED'})()"
        )
        slider_js = (
            "(()=>{return document.getElementById('aliyunCaptcha-sliding-slider')?'HAS':'NO'})()"
        )
        done_js = (
            "(()=>{const t=document.body.innerText||'';"
            "if(t.includes('积分已到账'))return 'DONE';"
            "const b=[...document.querySelectorAll('button')]"
            ".find(x=>(x.textContent||'').includes('每日积分已领取'));"
            "if(b&&b.disabled)return 'ALREADY';return 'PENDING'})()"
        )
        open_credit_js = (
            "(()=>{const b=document.querySelector('button[aria-label^=\"可用积分\"]');"
            "if(!b)return 'NO_CREDIT';b.click();return 'OPENED'})()"
        )
        credit_btn_js = (
            "(()=>{const b=[...document.querySelectorAll('button')]"
            ".find(x=>(x.textContent||'').includes('每日积分'));"
            "if(!b)return 'NO_BTN';const t=(b.textContent||'').trim();"
            "if(b.disabled||t.includes('已领取'))return 'ALREADY';"
            "b.click();return 'CLICKED_CLAIM'})()"
        )

        # 1) 等首页加载出「领取积分」按钮并点击（未领取时首页侧边栏有此卡片）
        out, hit = cdp_poll(port, claim_js, {"CLICKED"}, timeout=60)
        if not hit:
            # 首页无「领取积分」：多半已领取。进积分中心确认「每日积分」按钮状态。
            out2, _ = cdp_eval(open_credit_js, port)
            if out2 == "OPENED":
                time.sleep(1)
                out3, _ = cdp_eval(credit_btn_js, port)
                if out3 == "ALREADY":
                    log("[小浣熊] 每日积分已领取，跳过")
                    st[key] = today()
                    save_state(st)
                    return "already"
                if out3 != "CLICKED_CLAIM":
                    log(f"[小浣熊] 无法确认领取状态: {out3}")
                    return "failed"
            else:
                log(f"[小浣熊] 未找到领取入口: {out2}")
                return "failed"

        # 2) 等阿里云滑块验证码出现
        out, hit = cdp_poll(port, slider_js, {"HAS"}, timeout=15)
        if hit:
            # 3) 拖动滑块通过验证
            log("[小浣熊] 拖动滑块验证码...")
            r = subprocess.run(["node", SLIDE_MJS, str(port)],
                               capture_output=True, text=True, timeout=30, cwd=BASE)
            if r.returncode != 0:
                log(f"[小浣熊] 滑块拖动失败: {r.stdout.strip()} {r.stderr.strip()}")
                return "failed"
        # 4) 确认到账：出现「积分已到账」或按钮翻转为「每日积分已领取」
        out, hit = cdp_poll(port, done_js, {"DONE", "ALREADY"}, timeout=30)
        if not hit:
            log(f"[小浣熊] 领取后未确认到账: {out}")
            return "failed"
        log("[小浣熊] 每日积分领取成功")
        st[key] = today()
        save_state(st)
        return "claimed"
    except Exception as e:
        log(f"[小浣熊] 异常: {e!r}")
        return "failed"
    finally:
        if not was_running:
            kill_proc(img)
            time.sleep(1)


def workbuddy_claimed_today():
    """WorkBuddy 今日是否已发出 daily-checkin 领取请求（读客户端日志）。"""
    dlog = os.path.join(os.path.expanduser("~"), ".workbuddy", "logs",
                        dt.date.today().strftime("%Y-%m-%d"))
    if not os.path.isdir(dlog):
        return False
    pat = re.compile(r"check-in outgoing path=/v2/billing/meter/daily-checkin")
    for fn in os.listdir(dlog):
        if not fn.endswith(".log"):
            continue
        try:
            with open(os.path.join(dlog, fn), "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    if pat.search(line):
                        return True
        except Exception:
            continue
    return False


def do_workbuddy(force):
    key = "workbuddy"
    exe = r"D:\workbuddy\WorkBuddy.exe"
    img = "WorkBuddy-app.exe"  # 实际进程名是 WorkBuddy-app.exe，根目录 WorkBuddy.exe 只是启动器
    port = 9222
    st = load_state()
    if not force and st.get(key) == today():
        log("[WorkBuddy] 今日已完成，跳过")
        return "already"
    if not force and workbuddy_claimed_today():
        log("[WorkBuddy] 日志显示今日已领取（daily-checkin），跳过")
        st[key] = today()
        save_state(st)
        return "already"
    if not os.path.isfile(exe):
        log(f"[WorkBuddy] 未找到 {exe}")
        return "failed"
    # WorkBuddy 5.14.2+ 启动时会剥离 remote-debugging-port 等调试开关
    # （isOfficeDevToolsEnabled() 为假时走 stripBlockedDebugLaunchArgs），
    # 命令行传参与单实例重启的调试参数都不再生效。开发模式下 isDevToolsEnabled()
    # 为真：不剥离开关，且应用会读取 WORKBUDDY_REMOTE_DEBUGGING_PORT 自行开启 CDP。
    wb_env = os.environ.copy()
    wb_env["NODE_ENV"] = "development"
    wb_env["WORKBUDDY_REMOTE_DEBUGGING_PORT"] = str(port)
    was_running = proc_running(img)
    try:
        if not was_running:
            log("[WorkBuddy] 启动（CDP 调试端口）...")
            launch(exe, env=wb_env)
            if not wait_port(port, 150):
                log("[WorkBuddy] CDP 端口未就绪")
                return "failed"
        elif not wait_port(port, 10):
            # 已在运行但未开 CDP 端口（手动/自启动的普通实例），单实例会忽略后续启动，
            # 必须杀掉后再以开发模式重启才能启用调试端口。
            log("[WorkBuddy] 已运行但 CDP 端口未开启，重启以启用调试端口")
            kill_proc(img)
            time.sleep(2)
            launch(exe, env=wb_env)
            was_running = False
            if not wait_port(port, 150):
                log("[WorkBuddy] CDP 端口未就绪")
                return "failed"

        claim_js = (
            "(()=>{const hits=[];(function walk(r){let els;try{els=r.querySelectorAll('*')}catch(e){return}"
            "for(const e of els){if(e.shadowRoot)walk(e.shadowRoot);"
            "if(e.childElementCount===0&&(e.textContent||'').trim()==='立即领取')hits.push(e)}})(document);"
            "if(!hits.length)return 'NOT_FOUND';hits[0].click();return 'CLICKED'})()"
        )
        check_js = (
            "(()=>{let n=0;(function walk(r){let els;try{els=r.querySelectorAll('*')}catch(e){return}"
            "for(const e of els){if(e.shadowRoot)walk(e.shadowRoot);"
            "if(e.childElementCount===0&&(e.textContent||'').trim()==='立即领取')n++}})(document);"
            "return n===0?'GONE':'STILL:'+n})()"
        )

        out, hit = cdp_poll(port, claim_js, {"CLICKED"}, timeout=45)
        if hit:
            # 按钮消失可能要几秒，轮询确认；若按钮迟迟不消失，以日志 daily-checkin 为准
            gone = False
            end = time.time() + 15
            while time.time() < end:
                time.sleep(2)
                out2, _ = cdp_eval(check_js, port)
                if out2 == "GONE":
                    gone = True
                    break
            if gone or workbuddy_claimed_today():
                log("[WorkBuddy] 领取成功")
                st[key] = today()
                save_state(st)
                return "claimed"
            log("[WorkBuddy] 点击后既未见按钮消失也未记录到领取请求，视为失败")
            return "failed"
        # 轮询超时未出现「立即领取」按钮：再确认一次，按钮确实不存在则视为今日已领
        out2, _ = cdp_eval(check_js, port)
        if out2 == "GONE":
            log("[WorkBuddy] 未出现「立即领取」按钮，视为今日已领取")
            st[key] = today()
            save_state(st)
            return "already"
        log(f"[WorkBuddy] 未能领取（最终状态 {out2}）")
        return "failed"
    except Exception as e:
        log(f"[WorkBuddy] 异常: {e!r}")
        return "failed"
    finally:
        if not was_running:
            kill_proc(img)
            time.sleep(1)


def do_trae(force):
    key = "trae"
    exe = r"C:\Users\14976\AppData\Local\Programs\Trae CN\Trae CN.exe"
    img = "Trae CN.exe"
    port = 9223
    st = load_state()
    if not force and st.get(key) == today():
        log("[TRAE CN] 今日已完成，跳过")
        return "already"
    if not os.path.isfile(exe):
        log(f"[TRAE CN] 未找到 {exe}")
        return "failed"
    was_running = proc_running(img)
    try:
        if not was_running:
            log("[TRAE CN] 启动（--remote-debugging-port）...")
            launch(exe, ["--remote-debugging-port=" + str(port)])
        if not wait_port(port, 60):
            # TRAE 已在运行但未开 CDP 端口（手动启动/更新自重启），单实例应用会忽略
            # 后续 launch 的调试参数，必须杀掉后带端口重启才能控制。
            if was_running:
                log("[TRAE CN] 已运行但 CDP 端口未开启，重启以启用调试端口")
                kill_proc(img)
                time.sleep(2)
                launch(exe, ["--remote-debugging-port=" + str(port)])
                was_running = False
            if not wait_port(port, 60):
                log("[TRAE CN] CDP 端口未就绪")
                return "failed"

        user_check_js = (
            "(()=>{let el=null;(function walk(r){let els;try{els=r.querySelectorAll('*')}catch(e){return}"
            "for(const e of els){if(e.shadowRoot)walk(e.shadowRoot);"
            "if(!el&&e.tagName==='BUTTON'&&((e.className||'').toString().includes('accountTrigger')))el=e}})(document);"
            "return el?'FOUND':'NO_USER'})()"
        )
        open_user_js = (
            "(()=>{let trig=null,open=null;(function walk(r){let els;try{els=r.querySelectorAll('*')}catch(e){return}"
            "for(const e of els){if(e.shadowRoot)walk(e.shadowRoot);"
            "const c=(e.className||'').toString();"
            "if(!trig&&e.tagName==='BUTTON'&&c.includes('accountTrigger'))trig=e;"
            "if(!open&&e.tagName==='BUTTON'&&(e.textContent||'').trim()==='每日签到')open=e}})(document);"
            "if(open)return 'ALREADY_OPEN';if(!trig)return 'NO_USER';trig.click();return 'CLICKED_USER'})()"
        )
        open_checkin_js = (
            "(()=>{let btn=null;(function walk(r){let els;try{els=r.querySelectorAll('*')}catch(e){return}"
            "for(const e of els){if(e.shadowRoot)walk(e.shadowRoot);"
            "if(!btn&&e.tagName==='BUTTON'&&(e.textContent||'').trim()==='每日签到')btn=e}})(document);"
            "if(!btn)return 'NO_DAILY';btn.click();return 'OPENED'})()"
        )
        claim_js = (
            "(()=>{let btn=null;(function walk(r){let els;try{els=r.querySelectorAll('*')}catch(e){return}"
            "for(const e of els){if(e.shadowRoot)walk(e.shadowRoot);"
            "if(!btn&&e.tagName==='BUTTON'){const t=(e.textContent||'').trim();if(t==='签到'||t==='已领取')btn=e}}})(document);"
            "if(!btn)return 'NO_BUTTON';const t=(btn.textContent||'').trim();"
            "if(t==='已领取')return 'ALREADY';btn.click();return 'CLICKED'})()"
        )

        # 1) 等界面加载出账号入口
        out, hit = cdp_poll(port, user_check_js, {"FOUND"}, timeout=45)
        if not hit:
            log(f"[TRAE CN] 45 秒内未找到账号入口: {out}")
            return "failed"
        # 2) 打开账号菜单（已打开则跳过，避免再点一次把菜单切换回关闭）
        out, _ = cdp_eval(open_user_js, port)
        if out not in ("CLICKED_USER", "ALREADY_OPEN"):
            log(f"[TRAE CN] 打开账号菜单失败: {out}")
            return "failed"
        time.sleep(1.5)
        # 3) 点击菜单内「每日签到」打开签到横幅
        out, _ = cdp_eval(open_checkin_js, port)
        if out != "OPENED":
            log(f"[TRAE CN] 打开每日签到失败: {out}")
            return "failed"
        time.sleep(2)
        # 4) 横幅内找「签到」（未签）或「已领取」（已签）
        out, hit = cdp_poll(port, claim_js, {"CLICKED", "ALREADY"}, timeout=20)
        if out == "ALREADY":
            log("[TRAE CN] 已领取，跳过")
            st[key] = today()
            save_state(st)
            return "already"
        if not hit:
            log(f"[TRAE CN] 签到横幅内未找到按钮: {out}")
            return "failed"
        # 5) 已点击「签到」，确认变为「已领取」
        out3, hit3 = cdp_poll(port, claim_js, {"ALREADY"}, timeout=12)
        if not hit3:
            log(f"[TRAE CN] 签到后未确认到「已领取」: {out3}")
            return "failed"
        log("[TRAE CN] 签到成功")
        st[key] = today()
        save_state(st)
        return "claimed"
    except Exception as e:
        log(f"[TRAE CN] 异常: {e!r}")
        return "failed"
    finally:
        if not was_running:
            kill_proc(img)
            time.sleep(1)


PLATFORMS = {
    "raccoon": do_raccoon,
    "workbuddy": do_workbuddy,
    "trae": do_trae,
}


def main():
    ap = argparse.ArgumentParser(description="三平台每日自动签到")
    ap.add_argument("--only", help="只跑某个平台: raccoon/workbuddy/trae")
    ap.add_argument("--force", action="store_true", help="忽略今日已完成状态强制重跑")
    args = ap.parse_args()

    names = [args.only] if args.only else list(PLATFORMS)
    log("=" * 60)
    if not args.force and run_succeeded_today():
        log("今日已完整签到成功（状态/日志均有记录），不再重复运行")
        log("=" * 60)
        return 0
    if not wait_network():
        log(f"无可用网络，本次签到跳过：{', '.join(names)}")
        log("=" * 60)
        return 0
    log(f"开始签到：{', '.join(names)}  force={args.force}")
    results = {}
    for name in names:
        try:
            results[name] = PLATFORMS[name](args.force)
        except Exception as e:
            log(f"[{name}] 异常: {e!r}")
            results[name] = "failed"
    ok = sum(1 for v in results.values() if v in ("claimed", "already", "skip"))
    fail = sum(1 for v in results.values() if v == "failed")
    skip = sum(1 for v in results.values() if v == "skip")
    log(f"本次完成：成功/已签 {ok}，失败 {fail}  " +
        " ".join(f"{k}={v}" for k, v in results.items()))
    if args.only is None and fail == 0 and skip == 0:
        st = load_state()
        st["last_success"] = today()
        save_state(st)
        log("今日全部平台签到完成，已记录成功标记")
    log("=" * 60)
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        log(f"致命异常: {e!r}")
        sys.exit(1)
