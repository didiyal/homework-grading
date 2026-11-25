/**
 * 子页会话失效自救 hook（原 YuketangPage.handleReconnect 迁移，AC-V020-02）：
 * 清旧凭证 → 重新发起扫码 → 回 /yuketang 连接页。连接 UI（二维码轮询）单源在
 * 连接页：其挂载即轮询快照，connecting 态自然展示二维码，子页不再内嵌连接段。
 * 失败照原口径 message.error 透出后仍回连接页（页面快照自校正，用户可原地重连）。
 */
import { useCallback, useState } from 'react'
import { App as AntdApp } from 'antd'
import { useNavigate } from 'react-router-dom'
import { connectYuketang, disconnectYuketang } from '../../api/yuketang'
import { errText } from '../../shared/errorMessage'

export function useReconnectToHome(): { reconnecting: boolean; reconnectToHome: () => void } {
  const navigate = useNavigate()
  const { message } = AntdApp.useApp()
  const [reconnecting, setReconnecting] = useState(false)

  const reconnectToHome = useCallback(() => {
    setReconnecting(true)
    disconnectYuketang()
      .then(() => connectYuketang())
      .catch((err) => message.error(errText(err, '重新连接失败')))
      .finally(() => {
        setReconnecting(false)
        navigate('/yuketang')
      })
  }, [message, navigate])

  return { reconnecting, reconnectToHome }
}
