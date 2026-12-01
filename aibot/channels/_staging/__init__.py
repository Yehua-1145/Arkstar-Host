"""AI 写的插件先进这个目录，检查通过才由 sandbox.promote() 移到 channels/ 外层。

放在包内是为了让 `from .base import ...` 这种相对导入在试跑时也能用。
"""
