import { useEffect, useMemo, useRef } from 'react'
import mermaid from 'mermaid'

mermaid.initialize({
  startOnLoad: false,
  securityLevel: 'loose',
  theme: 'default',
  themeVariables: {
    fontSize: '16px',
    fontFamily: 'Inter, system-ui, -apple-system, Segoe UI, Roboto, sans-serif',
    primaryColor: '#f8fafc',
    primaryTextColor: '#000000',
    lineColor: '#000000',
    textColor: '#000000'
  },
  flowchart: { curve: 'linear', diagramPadding: 8, nodeSpacing: 40, rankSpacing: 70 }
})

export default function Mermaid({ chart, onSelect }){
  const id = useMemo(() => 'm' + Math.random().toString(36).slice(2), [])
  const ref = useRef(null)
  useEffect(() => {
    if (!chart) return
    let cancelled = false
    async function render() {
      try{
        const turns = (chart.match(/state\s+Turn\d+/g) || []).length
        const cols = (chart.match(/subgraph\s+COL_/g) || []).length
        let { svg } = await mermaid.render(id, chart)
        // Heuristic: widen SVG to avoid auto-scaling tiny text
        let widen = false; let minWidth = 0
        if (turns > 3){
          minWidth = Math.max(1200, turns * 360); widen = true
        } else if (cols > 3){
          minWidth = Math.max(1000, cols * 260); widen = true
        }
        if (widen){
          svg = svg.replace('<svg', `<svg style=\"min-width:${minWidth}px\"`)
        }
        if (!cancelled && ref.current){
          ref.current.style.overflowX = (turns > 3 || cols > 3) ? 'auto' : 'visible'
          ref.current.innerHTML = svg
          // Wire click handlers to nodes with ids like E<id>_<type>
          try{
            const els = ref.current.querySelectorAll('[id^="E"]')
            els.forEach(el => {
              const m = /^E(\d+)_/.exec(el.id)
              if (m){
                el.style.cursor = 'pointer'
                el.addEventListener('click', () => {
                  const fid = Number(m[1])
                  if (onSelect) onSelect(fid)
                })
              }
            })
          }catch(_){/* ignore */}
        }
      }catch(e){ if(ref.current){ ref.current.textContent = 'Diagram error: ' + e } }
    }
    render()
    return () => { cancelled = true }
  }, [chart, id])
  return <div className="svgwrap" ref={ref} />
}
