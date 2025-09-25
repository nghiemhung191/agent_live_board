import { useEffect, useState, useRef, useCallback } from 'react'

const api = {
  async sessions(){
    const r = await fetch('/api/sessions?scope=all');
    return await r.json();
  },
  async flows(session_id){
    const r = await fetch(`/api/flows?session_id=${encodeURIComponent(session_id)}&unique=true`)
    return await r.json();
  },
  async contentsById(session_id, flow_id){
    const r = await fetch(`/api/contents?session_id=${encodeURIComponent(session_id)}&flow_id=${encodeURIComponent(flow_id)}`)
    return await r.json();
  },
}

// Define color scheme for different message types
const MESSAGE_COLORS = {
  user_message: '#e3f2fd',      // Light blue
  agent_message: '#f3e5f5',     // Light purple
  agent_reasoning: '#fff3e0',   // Light orange
  function_call: '#e8f5e9',     // Light green
  response_completed: '#fce4ec', // Light pink
  error: '#ffebee',              // Light red
  default: '#f5f5f5'             // Light gray
}

export default function App(){
  const [sessions, setSessions] = useState([])
  const [sessionId, setSessionId] = useState(null)
  const [flows, setFlows] = useState([])
  const [selectedEventId, setSelectedEventId] = useState(null)
  const [loading, setLoading] = useState({sessions:false, flows:false})
  const [resuming, setResuming] = useState(false)
  const [resumeMsg, setResumeMsg] = useState('')
  const flowsSourceRef = useRef(null)
  const flowsReconnectRef = useRef(null)
  const flowsLoadedRef = useRef(false)
  const lastRenderedEventIdRef = useRef(null)
  const chatContainerRef = useRef(null)
  const autoScrollRef = useRef(true)
  const [sessionMeta, setSessionMeta] = useState({})
  const sessionIdRef = useRef(null)

  // Message type filtering
  const [selectedTypes, setSelectedTypes] = useState(new Set([
    'user_message',
    'agent_message',
    'agent_reasoning',
    'function_call',
    'response_completed'
  ]))

  useEffect(() => {
    sessionIdRef.current = sessionId
  }, [sessionId])

  useEffect(() => {
    autoScrollRef.current = true
  }, [sessionId])

  const handleSessionSelect = useCallback((sid, latestId = null) => {
    if (!sid) {
      sessionIdRef.current = null
      setSessionId(null)
      return
    }
    sessionIdRef.current = sid
    setSessionId(prev => (prev === sid ? prev : sid))
    setSessionMeta(prev => {
      const next = { ...prev }
      const existing = prev[sid]
      const baseline = Math.max(existing?.lastKnown ?? -1, existing?.lastSeen ?? -1)
      const provided = (typeof latestId === 'number' && !Number.isNaN(latestId)) ? latestId : baseline
      const finalKnown = Math.max(baseline, provided)
      next[sid] = {
        lastSeen: finalKnown,
        lastKnown: finalKnown,
        unread: 0,
      }
      return next
    })
  }, [])

  const parseEventId = useCallback((value) => {
    if (typeof value === 'number' && !Number.isNaN(value)) return value
    const parsed = Number.parseInt(value ?? '', 10)
    return Number.isNaN(parsed) ? -1 : parsed
  }, [])

  const getUnreadCount = useCallback((sid) => {
    return sessionMeta[sid]?.unread ?? 0
  }, [sessionMeta])

  useEffect(() => { // load sessions periodically
    let cancelled = false
    let first = true

    async function fetchSessions(){
      if (first) setLoading(s => ({...s, sessions:true}))
      try{
        const data = await api.sessions()
        if (cancelled) return
        setSessions(data)
        setSessionMeta(prev => {
          const next = {}
          const active = sessionIdRef.current
          data.forEach(s => {
            const latest = parseEventId(s.last_event_id)
            const prevEntry = prev[s.session_id]
            const lastKnown = Math.max(prevEntry?.lastKnown ?? -1, latest)
            let lastSeen = prevEntry?.lastSeen ?? lastKnown
            if (lastSeen > lastKnown) lastSeen = lastKnown
            let unread = prevEntry?.unread ?? 0
            if (s.session_id === active) {
              lastSeen = lastKnown
              unread = 0
            } else {
              unread = Math.max(0, lastKnown - lastSeen)
            }
            next[s.session_id] = { lastKnown, lastSeen, unread }
          })
          return next
        })

        let active = sessionIdRef.current
        if (!active || !data.some(s => s.session_id === active)) {
          const fallback = data[0]?.session_id ?? null
          if (fallback) {
            const latest = parseEventId(data[0].last_event_id)
            handleSessionSelect(fallback, latest)
          } else {
            handleSessionSelect(null)
          }
        }
      }catch(e){
        // ignore fetch errors; next poll will retry
      }finally{
        if (!cancelled && first) setLoading(s => ({...s, sessions:false}))
        first = false
      }
    }

    fetchSessions()
    const timer = setInterval(fetchSessions, 5000)
    return () => { cancelled = true; clearInterval(timer) }
  }, [handleSessionSelect, parseEventId])

  // Clean up any active EventSource when component unmounts
  useEffect(() => {
    return () => {
      if (flowsReconnectRef.current) {
        clearTimeout(flowsReconnectRef.current)
        flowsReconnectRef.current = null
      }
      if (flowsSourceRef.current) {
        flowsSourceRef.current.close()
        flowsSourceRef.current = null
      }
    }
  }, [])

  useEffect(() => {
    const el = chatContainerRef.current
    if (!el) return
    const handleScroll = () => {
      const bottomGap = el.scrollHeight - el.scrollTop - el.clientHeight
      autoScrollRef.current = bottomGap < 80
    }
    el.addEventListener('scroll', handleScroll, { passive: true })
    return () => el.removeEventListener('scroll', handleScroll)
  }, [])

  useEffect(() => { // subscribe to session flow updates via SSE
    if (flowsReconnectRef.current) {
      clearTimeout(flowsReconnectRef.current)
      flowsReconnectRef.current = null
    }
    if (flowsSourceRef.current) {
      flowsSourceRef.current.close()
      flowsSourceRef.current = null
    }
    flowsLoadedRef.current = false
    setFlows([])
    setSelectedEventId(null)
    autoScrollRef.current = true

    if (!sessionId) return

    setLoading(s => ({...s, flows:true}))

    const connect = () => {
      const source = new EventSource(`/api/flows_stream?session_id=${encodeURIComponent(sessionId)}`)
      flowsSourceRef.current = source

      source.onmessage = (event) => {
        try {
          const payload = JSON.parse(event.data)
          if (payload && Array.isArray(payload.events)) {
            setFlows(payload.events)
            const events = payload.events
            const lastIdRaw = events.length ? events[events.length - 1].id : null
            setSessionMeta(prev => {
              const sid = sessionIdRef.current
              if (!sid) return prev
              const latestCandidate = (typeof lastIdRaw === 'number' && !Number.isNaN(lastIdRaw))
                ? lastIdRaw
                : Math.max(prev[sid]?.lastKnown ?? -1, prev[sid]?.lastSeen ?? -1)
              const entry = prev[sid]
              const lastKnown = Math.max(entry?.lastKnown ?? -1, latestCandidate)
              const lastSeen = lastKnown
              if (entry && entry.lastKnown === lastKnown && entry.lastSeen === lastSeen && entry.unread === 0) {
                return prev
              }
              return { ...prev, [sid]: { lastKnown, lastSeen, unread: 0 } }
            })
            if (!flowsLoadedRef.current) {
              setLoading(s => ({...s, flows:false}))
              flowsLoadedRef.current = true
            }
          }
        } catch (err) {
          // ignore JSON parse errors; next message will retry
        }
      }

      source.onerror = () => {
        if (flowsSourceRef.current === source) {
          source.close()
          flowsSourceRef.current = null
        }
        if (!flowsLoadedRef.current) {
          setLoading(s => ({...s, flows:false}))
        }
        flowsReconnectRef.current = setTimeout(connect, 2000)
      }
    }

    connect()

    return () => {
      if (flowsReconnectRef.current) {
        clearTimeout(flowsReconnectRef.current)
        flowsReconnectRef.current = null
      }
      if (flowsSourceRef.current) {
        flowsSourceRef.current.close()
        flowsSourceRef.current = null
      }
    }
  }, [sessionId])

  useEffect(() => {
    if (flows.length === 0) {
      setSelectedEventId(null)
      return
    }
    const lastEvent = flows[flows.length - 1]
    lastRenderedEventIdRef.current = lastEvent?.id ?? null

    setSelectedEventId(prev => {
      const lastId = lastEvent?.id
      if (lastId == null) return prev
      if (prev == null || !flows.some(ev => ev.id === prev) || lastId > prev) {
        return lastId
      }
      return prev
    })

    const scrollToLast = () => {
      const lastId = lastRenderedEventIdRef.current
      if (lastId == null) return
      const container = chatContainerRef.current
      if (!container) return
      if (!autoScrollRef.current) return
      const lastEl = document.getElementById(`chat-item-${lastId}`)
      if (lastEl) {
        lastEl.scrollIntoView({ block: 'end', behavior: 'smooth' })
      } else {
        container.scrollTop = container.scrollHeight
      }
    }

    requestAnimationFrame(scrollToLast)
  }, [flows])

  useEffect(() => {
    if (selectedEventId == null) return
    const el = document.getElementById(`flow-item-${selectedEventId}`)
    if (el) el.scrollIntoView({ block: 'center' })
    const chat = document.getElementById(`chat-item-${selectedEventId}`)
    if (chat) chat.scrollIntoView({ block: 'end', behavior: 'smooth' })
  }, [selectedEventId])

  // Get unique message types from flows
  const messageTypes = [...new Set(flows.map(f => f.type))].sort()

  // Filter flows based on selected types and maintain ID order
  const filteredFlows = flows
    .filter(flow => selectedTypes.has(flow.type))
    .sort((a, b) => a.id - b.id)

  // Toggle message type filter
  const toggleMessageType = (type) => {
    const newTypes = new Set(selectedTypes)
    if (newTypes.has(type)) {
      newTypes.delete(type)
    } else {
      newTypes.add(type)
    }
    setSelectedTypes(newTypes)
  }

  // Select all / deselect all
  const toggleAllTypes = () => {
    if (selectedTypes.size === messageTypes.length) {
      setSelectedTypes(new Set())
    } else {
      setSelectedTypes(new Set(messageTypes))
    }
  }

  async function onResume(){
    if (!sessionId) return
    try{
      setResuming(true)
      setResumeMsg('')
      const res = await fetch('/api/resume', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ session_id: sessionId }) })
      const data = await res.json().catch(() => null)
      if (!res.ok) throw new Error(data?.detail || 'Failed to start resume')
      setResumeMsg(`Launched: ${data.window}`)
    }catch(e){
      setResumeMsg(`Error: ${e.message || e}`)
    }finally{
      setResuming(false)
    }
  }

  return (
    <>
      <header>
        <strong>Codex Session Dashboard</strong>
      </header>
      <main>
        <div className="grid grid-2col">
          <div className="col sessions-col">
            <header className="toolbar">
              <span className="section-title">Sessions</span>
              <span style={{marginLeft:'auto'}}>
                <button disabled={!sessionId || resuming} onClick={onResume}> {resuming? 'Starting…' : 'Resume Selected'} </button>
              </span>
            </header>
            <ul className="list">
              {sessions.map(s => {
                const isActive = sessionId === s.session_id
                const latestId = parseEventId(s.last_event_id)
                const unread = getUnreadCount(s.session_id)
                const metaTextParts = []
                metaTextParts.push(s.date)
                if (s.last_ts) metaTextParts.push(timeAgo(s.last_ts) + ' ago')
                metaTextParts.push(`${formatTokens(s.tokens_total)} tokens`)
                if (s.index != null) metaTextParts.push(`#${s.index}`)
                const metaText = metaTextParts.filter(Boolean).join(' · ')
                return (
                  <li
                    key={s.session_id}
                    className={"item" + (isActive ? ' active' : '')}
                    onClick={() => handleSessionSelect(s.session_id, latestId)}
                  >
                    <div><strong>{s.fullname}</strong></div>
                    <div className="muted session-meta">
                      <span>{metaText}</span>
                      {unread > 0 && <span className="unread-badge">({unread})</span>}
                    </div>
                    <div className="muted wrap" style={{whiteSpace:'pre-line'}}>{formatFirstInput(s)}</div>
                  </li>
                )
              })}
              {sessions.length===0 && <li className="item muted">{loading.sessions? 'Loading...' : 'No sessions found'}</li>}
            </ul>
            {resumeMsg && <div className="muted" style={{padding:'6px 10px'}}>{resumeMsg}</div>}
          </div>

          <div className="col chat-col">
            <header className="toolbar toolbar-expanded">
              <div className="toolbar-row">
                <span className="section-title">Chat</span>
                <span className="muted" style={{marginLeft:'auto'}}>
                  {filteredFlows.length} of {flows.length} messages
                </span>
              </div>
              {messageTypes.length > 0 && (
                <div className="filter-controls">
                  <span className="filter-label">Filter by type:</span>
                  <div className="filter-options">
                    <label className="filter-checkbox">
                      <input
                        type="checkbox"
                        checked={selectedTypes.size === messageTypes.length}
                        onChange={toggleAllTypes}
                      />
                      <span>All</span>
                    </label>
                    {messageTypes.map(type => {
                      return (
                        <label key={type} className="filter-checkbox">
                          <input
                            type="checkbox"
                            checked={selectedTypes.has(type)}
                            onChange={() => toggleMessageType(type)}
                          />
                          <span
                            className="filter-type-label"
                            style={{
                              backgroundColor: MESSAGE_COLORS[type] || MESSAGE_COLORS.default,
                              padding: '2px 6px',
                              borderRadius: '4px',
                              fontSize: '11px'
                            }}
                          >
                            {type}
                          </span>
                        </label>
                      )
                    })}
                  </div>
                </div>
              )}
            </header>
            <div className="chat-container" ref={chatContainerRef}>
              {filteredFlows.length===0 && flows.length > 0 && (
                <div className="muted" style={{padding:'20px', textAlign:'center'}}>
                  No messages match the selected filters
                </div>
              )}
              {flows.length===0 && <div className="muted" style={{padding:'20px', textAlign:'center'}}>{loading.flows? 'Loading...' : 'No messages yet'}</div>}
              {filteredFlows.map(ev => (
                <ChatMessage key={ev.id} event={ev} active={selectedEventId===ev.id} onSelect={() => setSelectedEventId(ev.id)} />
              ))}
            </div>
          </div>

        </div>
      </main>
    </>
  )
}

// ChatMessage component with colored backgrounds based on message type
function ChatMessage({ event, active, onSelect }) {
  const bgColor = MESSAGE_COLORS[event.type] || MESSAGE_COLORS.default;
  const formatTime = (timestamp) => {
    try {
      const date = new Date(timestamp);
      if (Number.isNaN(date.getTime())) return timestamp || ''
      const localeTime = date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false })
      const milliseconds = String(date.getMilliseconds()).padStart(3, '0');
      const offsetMinutes = -date.getTimezoneOffset();
      const sign = offsetMinutes >= 0 ? '+' : '-';
      const absMinutes = Math.abs(offsetMinutes);
      const offsetHours = String(Math.floor(absMinutes / 60)).padStart(2, '0');
      const offsetMins = String(absMinutes % 60).padStart(2, '0');
      return `${localeTime}.${milliseconds} UTC${sign}${offsetHours}:${offsetMins}`;
    } catch(e) {
      return timestamp || '';
    }
  };

  // Use the full message type as label
  const messageTypeLabel = event.type;

  return (
    <div
      className={`chat-message ${active ? 'active' : ''}`}
      style={{ backgroundColor: bgColor }}
      onClick={onSelect}
      id={`chat-item-${event.id}`}
    >
      <div className="message-header">
        <span className="message-number">#{event.id}</span>
        <span className="message-type">{messageTypeLabel}</span>
        <span className="message-time">{formatTime(event.timestamp)}</span>
      </div>
      <div className="message-content">
        {event.text || <span className="muted">(No content)</span>}
      </div>
    </div>
  );
}

function formatTokens(n){
  if (n == null) return '0';
  if (n >= 1e9) return (n/1e9).toFixed(1) + 'B'
  if (n >= 1e6) return (n/1e6).toFixed(1) + 'M'
  if (n >= 1e3) return (n/1e3).toFixed(1) + 'k'
  return String(n)
}
function formatFirstInput(session){
  const raw = (session?.first_user_input || '').trim()
  if (!raw) return session?.session_id || ''
  const lines = raw.split(/\r?\n/).slice(0, 2)
  const text = lines.join('\n').trim()
  return text || session?.session_id || ''
}
function timeAgo(iso){
  try{
    const t = new Date(iso).getTime();
    const now = Date.now();
    let diff = Math.max(0, Math.floor((now - t)/1000));
    const d = Math.floor(diff/86400); diff -= d*86400;
    const h = Math.floor(diff/3600); diff -= h*3600;
    const m = Math.floor(diff/60);
    if (d>0) return `${d}d ${h}h`;
    if (h>0) return `${h}h ${m}m`;
    if (m>0) return `${m}m`;
    return 'just now';
  }catch(e){ return '' }
}
