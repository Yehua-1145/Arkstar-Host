#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""低速快速登录重试的调度策略单测（纯 Java 逻辑，桌面 JVM 跑，不需要设备）。

用法（在源码根目录）：
    & D:\\py\\python.exe tools\\test_proto_retry.py

流程：javac 编译
  · apk_src_v2/src/com/botagent/ProtoRetryPolicy.java
  · tools/ProtoRetryPolicyTest.java
到临时目录 → 再用 java 跑断言。退出码 0 = 全部通过。
（这是实验版 2.2.277-exp.1 的自检入口之一；preflight.py 不含它，单独跑。）
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC_ROOT = os.path.dirname(HERE)
POLICY = os.path.join(SRC_ROOT, "apk_src_v2", "src", "com", "botagent",
                      "ProtoRetryPolicy.java")
TEST = os.path.join(HERE, "ProtoRetryPolicyTest.java")


def find_tool(name):
    """按 JAVA_HOME → PATH 找 javac/java，返回绝对路径或 None。"""
    exe = name + (".exe" if os.name == "nt" else "")
    cands = []
    java_home = os.environ.get("JAVA_HOME")
    if java_home:
        cands.append(os.path.join(java_home, "bin", exe))
    cands.append(exe)
    for cand in cands:
        if os.path.dirname(cand):
            if os.path.isfile(cand):
                return cand
            continue
        found = shutil.which(cand)
        if found:
            return found
    return None


def main():
    javac = find_tool("javac")
    java = find_tool("java")
    if not javac or not java:
        print("[FAIL] 找不到 javac/java（设置 JAVA_HOME 或把 JDK bin 加进 PATH）")
        return 1
    for path in (POLICY, TEST):
        if not os.path.isfile(path):
            print("[FAIL] 缺源文件: " + path)
            return 1
    tmp = tempfile.mkdtemp(prefix="_proto_retry_test_")
    try:
        compile_ret = subprocess.run(
            [javac, "-encoding", "UTF-8", "-d", tmp, POLICY, TEST],
            capture_output=True, text=True, encoding="utf-8", errors="replace")
        if compile_ret.returncode != 0:
            print("[FAIL] javac 编译失败")
            print(((compile_ret.stdout or "") + (compile_ret.stderr or "")).strip())
            return 1
        run_ret = subprocess.run(
            [java, "-cp", tmp, "com.botagent.ProtoRetryPolicyTest"],
            capture_output=True, text=True, encoding="utf-8", errors="replace")
        out = ((run_ret.stdout or "") + (run_ret.stderr or "")).strip()
        if out:
            print(out)
        if run_ret.returncode != 0:
            print("[FAIL] 调度策略断言失败")
            return 1
        print("[ OK ] ProtoRetryPolicy 单测通过（javac + java，无需设备）")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
