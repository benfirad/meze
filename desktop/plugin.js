// Hermes Desktop SDK plugin for MEZE — Fox Basic Edition (strictly inside @hermes/plugin-sdk)
import { host, haptic } from '@hermes/plugin-sdk'
import { useEffect, useState, useCallback } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'

function MezeMark({ accent }) {
  const fill = accent || '#e86a2c'
  return jsxs('svg', {
    viewBox: '0 0 64 64',
    width: 20,
    height: 20,
    fill: 'none',
    className: 'shrink-0',
    children: [
      jsx('polygon', { points: '10,12 25,24 14,34', fill }),
      jsx('polygon', { points: '54,12 39,24 50,34', fill }),
      jsx('polygon', { points: '14,17 22,24 16,29', fill: '#241e1b' }),
      jsx('polygon', { points: '50,17 42,24 48,29', fill: '#241e1b' }),
      jsx('polygon', { points: '14,34 25,24 39,24 50,34 32,54', fill }),
      jsx('polygon', { points: '14,34 25,38 32,54', fill: '#f7e7d3' }),
      jsx('polygon', { points: '50,34 39,38 32,54', fill: '#f7e7d3' }),
      jsx('circle', { cx: 24.5, cy: 34, r: 2.2, fill: '#181513' }),
      jsx('circle', { cx: 39.5, cy: 34, r: 2.2, fill: '#181513' }),
      jsx('polygon', { points: '28.5,47 35.5,47 32,52.5', fill: '#181513' })
    ]
  })
}

function MezePane({ ctx }) {
  const [status, setStatus] = useState(null)
  const [error, setError] = useState('')
  const [cmd, setCmd] = useState('')
  const [busy, setBusy] = useState(false)

  const refresh = useCallback(async () => {
    try {
      const data = await ctx.rest('/status')
      if (data && data.ok) {
        setStatus(data)
        setError('')
      } else {
        setStatus(null)
        setError((data && data.error) || 'MEZE hub offline. Run `hermes meze start`.')
      }
    } catch (err) {
      setStatus(null)
      setError(err && err.message ? err.message : 'Unable to reach MEZE backend.')
    }
  }, [ctx])

  useEffect(() => {
    refresh()
    const stop = ctx.setInterval(refresh, 4000)
    return () => {
      if (typeof stop === 'function') stop()
    }
  }, [ctx, refresh])

  const sendCommand = async (text) => {
    const trimmed = (text || '').trim()
    if (!trimmed || busy) return
    setBusy(true)
    try {
      const res = await ctx.rest('/command', {
        method: 'POST',
        body: JSON.stringify({ text: trimmed })
      })
      if (res && res.reply) {
        host.notify({ kind: 'info', message: `MEZE: ${res.reply}` })
      }
      await refresh()
    } finally {
      setBusy(false)
    }
  }

  const toggleShield = async () => {
    haptic('tap')
    const nextLocked = !(status && status.manual_shield_lock)
    await ctx.rest('/shield', {
      method: 'POST',
      body: JSON.stringify({ locked: nextLocked })
    })
    await refresh()
  }

  const shieldLocked = Boolean(status && status.manual_shield_lock)
  const screen = (status && status.screen) || {}
  const metrics = (status && status.metrics) || {}
  const approvals = (status && status.pending_approvals) || []
  const webhooks = (status && status.webhook_triggers) || []
  const sent = metrics.video_frames_sent || 0
  const saved = metrics.frames_saved_vs_1fps || 0
  const savedPct = sent + saved > 0 ? Math.round((saved / (sent + saved)) * 100) : 100
  const accent = shieldLocked || approvals.length > 0 ? '#f59e0b' : '#e86a2c'

  return jsxs('div', {
    className: 'flex h-full flex-col gap-3 overflow-y-auto p-3 text-xs',
    children: [
      jsxs('div', {
        className: 'flex items-center justify-between rounded-full border border-(--ui-border-subtle) px-3 py-2',
        children: [
          jsxs('div', {
            className: 'flex items-center gap-2 min-w-0',
            children: [
              jsx(MezeMark, { accent }),
              jsxs('div', {
                className: 'flex flex-col min-w-0',
                children: [
                  jsx('span', { className: 'text-xs font-bold tracking-[0.2em]', children: 'MEZE' }),
                  jsx('span', {
                    className: 'truncate text-[10px] text-(--ui-text-tertiary)',
                    children: status
                      ? `${status.voice || 'Puck'} · ${status.connected_clients || 0} client(s)`
                      : 'Standby / Offline'
                  })
                ]
              })
            ]
          }),
          jsx('button', {
            type: 'button',
            className: 'rounded-full px-2.5 py-1 text-[10px] font-medium bg-(--ui-bg-subtle) hover:opacity-90',
            onClick: refresh,
            children: 'Sync'
          })
        ]
      }),

      error
        ? jsx('div', {
            className: 'rounded-xl border border-(--ui-border-subtle) p-2.5 text-(--ui-text-secondary)',
            children: error
          })
        : null,

      approvals.length > 0
        ? jsxs('div', {
            className: 'rounded-xl border border-amber-500/50 bg-amber-500/10 p-2.5 text-amber-200',
            children: [
              jsx('div', { className: 'text-[10px] font-bold tracking-widest uppercase text-amber-400', children: 'E.D.I.T.H. Approval Required' }),
              jsx('div', { className: 'mt-1', children: approvals[0].summary || approvals[0].kind })
            ]
          })
        : null,

      jsxs('div', {
        className: 'rounded-xl border border-(--ui-border-subtle) p-2.5 flex flex-col gap-2',
        children: [
          jsxs('div', {
            className: 'flex items-baseline justify-between',
            children: [
              jsx('span', { className: 'text-xl font-bold text-emerald-400 tabular-nums', children: `${savedPct}%` }),
              jsx('span', { className: 'text-[10px] text-(--ui-text-tertiary)', children: 'Vision frames saved' })
            ]
          }),
          jsxs('div', {
            className: 'grid grid-cols-3 gap-1.5 text-center',
            children: [
              jsxs('div', {
                className: 'rounded-lg border border-(--ui-border-subtle) py-1.5',
                children: [
                  jsx('div', { className: 'font-bold tabular-nums', children: String(sent) }),
                  jsx('div', { className: 'text-[9px] text-(--ui-text-tertiary)', children: 'ROI' })
                ]
              }),
              jsxs('div', {
                className: 'rounded-lg border border-(--ui-border-subtle) py-1.5',
                children: [
                  jsx('div', { className: 'font-bold tabular-nums', children: String(metrics.fastpath_hits || 0) }),
                  jsx('div', { className: 'text-[9px] text-(--ui-text-tertiary)', children: '0-Tok' })
                ]
              }),
              jsxs('div', {
                className: 'rounded-lg border border-(--ui-border-subtle) py-1.5',
                children: [
                  jsx('div', { className: 'font-bold tabular-nums', children: String(metrics.sensitive_blocks || 0) }),
                  jsx('div', { className: 'text-[9px] text-(--ui-text-tertiary)', children: 'Shield' })
                ]
              })
            ]
          })
        ]
      }),

      jsxs('div', {
        className: 'rounded-xl border border-(--ui-border-subtle) p-2.5 flex flex-col gap-1',
        children: [
          jsx('div', { className: 'text-[10px] font-semibold tracking-widest uppercase text-(--ui-text-tertiary)', children: 'Active Screen' }),
          jsx('div', {
            className: 'truncate',
            children: screen.sensitive
              ? `PrivacyShield Active (${screen.shield_reason || 'sensitive window'})`
              : (screen.app ? `${screen.app} — ${screen.title || ''}` : 'No HUD window reported yet')
          }),
          screen.selected_text
            ? jsx('div', {
                className: 'truncate text-(--ui-text-tertiary)',
                children: `Selection: ${screen.selected_text}`
              })
            : null
        ]
      }),

      jsxs('div', {
        className: 'flex flex-wrap gap-1.5',
        children: [
          jsx('button', {
            type: 'button',
            className: 'rounded-full px-3 py-1.5 font-medium bg-(--ui-bg-subtle)',
            onClick: toggleShield,
            children: shieldLocked ? 'Unlock Shield' : 'Lock Shield'
          }),
          jsx('button', {
            type: 'button',
            className: 'rounded-full px-3 py-1.5 font-medium bg-(--ui-bg-subtle)',
            onClick: () => {
              haptic('tap')
              sendCommand('capture screen')
            },
            children: 'Snap ROI'
          }),
          jsx('button', {
            type: 'button',
            className: 'rounded-full px-3 py-1.5 font-medium bg-red-900/50 text-red-200',
            onClick: () => {
              haptic('warning')
              sendCommand('emergency stop')
            },
            children: 'Esc×2'
          })
        ]
      }),

      webhooks.length > 0
        ? jsxs('div', {
            className: 'rounded-xl border border-(--ui-border-subtle) p-2.5 flex flex-col gap-1.5',
            children: [
              jsx('div', { className: 'text-[10px] font-semibold tracking-widest uppercase text-(--ui-text-tertiary)', children: '0-Token Triggers' }),
              jsx('div', {
                className: 'flex flex-wrap gap-1',
                children: webhooks.slice(0, 8).map((phrase) =>
                  jsx('button', {
                    key: phrase,
                    type: 'button',
                    className: 'rounded-md px-2 py-0.5 text-[11px] bg-(--ui-bg-subtle)',
                    onClick: () => {
                      haptic('tap')
                      sendCommand(phrase)
                    },
                    children: phrase
                  })
                )
              })
            ]
          })
        : null,

      jsxs('form', {
        onSubmit: async (e) => {
          e.preventDefault()
          const next = cmd
          setCmd('')
          await sendCommand(next)
        },
        className: 'flex gap-1.5 rounded-full border border-(--ui-border-subtle) p-1 pl-3',
        children: [
          jsx('input', {
            type: 'text',
            value: cmd,
            onChange: (e) => setCmd(e.target.value),
            placeholder: 'Command or macro...',
            className: 'flex-1 bg-transparent text-xs outline-none'
          }),
          jsx('button', {
            type: 'submit',
            disabled: busy,
            className: 'rounded-full px-3 py-1 font-medium bg-(--ui-bg-subtle)',
            children: 'Send'
          })
        ]
      })
    ]
  })
}

function MezeStatusChip({ ctx }) {
  const [state, setState] = useState({ label: 'MEZE', accent: '#38e8ff' })

  useEffect(() => {
    const poll = async () => {
      try {
        const data = await ctx.rest('/status')
        if (data && data.ok) {
          if (data.manual_shield_lock) setState({ label: 'MEZE · Shield', accent: '#ffb020' })
          else if ((data.pending_approvals || []).length > 0) setState({ label: 'MEZE · Approval', accent: '#ffb020' })
          else if (data.connected_clients > 0) setState({ label: 'MEZE · Live', accent: '#38e8ff' })
          else setState({ label: 'MEZE', accent: '#38e8ff' })
        } else {
          setState({ label: 'MEZE · Off', accent: '#647085' })
        }
      } catch {
        setState({ label: 'MEZE · Off', accent: '#647085' })
      }
    }
    poll()
    const stop = ctx.setInterval(poll, 7000)
    return () => {
      if (typeof stop === 'function') stop()
    }
  }, [ctx])

  return jsxs('button', {
    type: 'button',
    className: 'inline-flex items-center gap-1.5 px-1.5 text-[0.6875rem] text-(--ui-text-tertiary)',
    onClick: () => {
      haptic('tap')
      host.notify({ kind: 'info', message: `${state.label} — Open the MEZE HUD pane for controls.` })
    },
    children: [
      jsx(MezeMark, { accent: state.accent }),
      jsx('span', { children: state.label })
    ]
  })
}

export default {
  id: 'meze',
  name: 'MEZE',
  defaultEnabled: false,
  register(ctx) {
    ctx.register({
      id: 'hud-pane',
      area: 'panes',
      title: 'MEZE',
      data: { placement: 'right', width: '316px', collapsible: true },
      render: () => jsx(MezePane, { ctx })
    })
    ctx.register({
      id: 'status-chip',
      area: 'statusBar.right',
      order: 125,
      render: () => jsx(MezeStatusChip, { ctx })
    })
  }
}
