/**
 * 雨课堂会话状态跨组件同步事件（P-039）：连接态改在顶栏展示后，/yuketang 页与
 * 顶栏各持一份只读快照，需互相广播——/yuketang 页连接成功/断开、顶栏断开时广播；
 * 监听方（顶栏连接态 hook、/yuketang 页）收到事件后重拉 GET /session 快照校正
 * 各自界面（只读 GET，无副作用）。事件名收敛在此，防散落字符串。
 */
export const YUKETANG_SESSION_CHANGED = 'yuketang:session-changed'

export function notifyYuketangSessionChanged(): void {
  window.dispatchEvent(new Event(YUKETANG_SESSION_CHANGED))
}
