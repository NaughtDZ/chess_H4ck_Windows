"""
Entry point for Chess Assistant Overlay Application.
"""
import ctypes
import sys
from ui.app_window import ChessOverlayApp


def setup_dpi_awareness():
    """Set process DPI awareness for sharp rendering and accurate coordinate mapping on Windows."""
    try:
        # Per-monitor DPI aware (v2)
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            # System DPI aware fallback
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def main():
    setup_dpi_awareness()
    print("==================================================")
    print("  Chess Assistant Overlay (国际象棋透明悬浮辅助)  ")
    print("==================================================")
    print("快捷键说明:")
    print("  ESC       : 退出程序")
    print("  R / r     : 重置棋盘开局")
    print("  M / m     : 切换自由沙盒编辑模式 (可任意摆子/右键加兵/滚轮换子，并独立记谱供复盘)")
    print("  T / t     : 强制切换当前走棋方 (不改变我方颜色)")
    print("  F / f     : 只翻转棋盘朝向 (不改变我方颜色和回合)")
    print("  ← (Left)  : 撤销上一步操作 (复盘模式下: 上一步)")
    print("  → (Right) : 对当前走棋方(白/黑)触发 AI 鼠标自动化执行推荐走法 (穿透底层) (复盘模式下: 下一步)")
    print("  Home/End  : 复盘模式下跳到开头 / 末尾")
    print("  顶部拖拽  : 移动悬浮窗位置")
    print("  右下角拖拽: 自由缩放棋盘大小")
    print("  我执黑    : 只切换我方执黑/执白 (不翻转棋盘)；输入对方走法后自动切到黑方")
    print("  透明度滑块: 状态栏最下方一行实时调节悬浮窗透明度 (25% - 100%)")
    print("  未选棋子  : 自动显示各格受到的攻击风险 (数字=敌方攻击子数)")
    print("  选中棋子  : 自动显示各合法落点走后的引擎评分收益 (走棋方视角)")
    print("  悬停预览  : 悬停任意格显示绿色十字；按住 Ctrl 显示所有可攻击此格的棋子(红箭头)；选中棋子后悬停合法落点显示单步进攻/掩护/被掩护/牵制/闪击箭头")
    print("  Shift     : 普通对弈/沙盒按住 Shift 显示红箭头之后的后续 PV：青绿=白方、紫粉=黑方，数字表示顺序")
    print("  沙盒模式  : 状态栏出现白/黑提示、风险/收益 四个开关，以及白走/黑走切换")
    print("  沙盒说明  : 己方棋子不能互吃；右键棋子删除、右键空格添加当前执棋方的兵；选中棋子后滚轮按 兵→马→象→车→后→王 循环（反向滚轮反向）；自由移动/编辑/换边会记入沙盒记录，可用「复盘」查看")
    print("  AI棋力    : 点击「⚙」打开引擎与棋力设置悬浮窗（ELO/无限制、搜索深度/时间、线程/置换表等，20 项参数，? 悬停说明）；「深度分析」可手动深搜当前局面；「残局库」可加载 Syzygy 残局库")
    print("  引擎设置  : 设置窗内的参数带安全范围和内置默认值；应用后主分析立即刷新，深度/复盘参数在下次任务生效，自动保存到程序目录 .engine.ini")
    print("  导出棋谱  : AI棋力行右侧按钮；普通模式导出 txt 棋谱，撤销会同步移除最后一步")
    print("  AI点评    : 顶部按钮开关 LLM 点评悬浮窗；可调 AI 上下文前后步数（对弈/沙盒最近X步，复盘选中步前后X/Y步）；流式输出+停止、分页、Markdown、页内追问、关闭思考；API 配置自动保存到程序目录 .config.ini")
    print("  复盘      : 状态栏「复盘」查看最近对局；导入PGN自动预分析并标注 !/!!/?/??；导入FEN；支持中盘；棋盘可走合法着法研究变体，点击主线返回；Esc退出复盘")
    print("  复盘变式  : 复盘面板上方的三行「引擎建议变式」可点击；点一条自动按该变式走第一步，然后继续计算三条新建议")
    print("==================================================")

    app = ChessOverlayApp()
    try:
        app.mainloop()
    except KeyboardInterrupt:
        try:
            app._cancel_review_analysis(silent=True)
        except Exception:
            pass
        try:
            app.tablebase.close()
        except Exception:
            pass
        app.engine_worker.stop()
        sys.exit(0)


if __name__ == "__main__":
    main()
