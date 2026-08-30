/**
 * AppShell — three-panel layout:
 *   [FaultBrowser 260px] | [ChatPanel flex] | [CitationDrawer 280px, collapsible]
 *
 * The citation drawer is hidden by default and opens when the user
 * clicks a "view citations" link inside a chat message. It can also be
 * toggled via the toolbar button.
 */
import { useState, useCallback } from 'react'
import FaultBrowser from './faults/FaultBrowser.jsx'
import ChatPanel from './chat/ChatPanel.jsx'
import CitationDrawer from './citations/CitationDrawer.jsx'
import { cn } from '../lib/utils.js'
import { USE_MOCK } from '../api/client.js'
import { PanelRightOpen, PanelRightClose } from 'lucide-react'

export default function AppShell() {
  const [selectedFaultId, setSelectedFaultId] = useState(null)
  const [prefillQuestion, setPrefillQuestion] = useState(null)
  const [drawerOpen, setDrawerOpen] = useState(false)
  const [citations, setCitations] = useState([])
  const [citationScores, setCitationScores] = useState({})

  const handleFaultSelect = useCallback((fault, prompt) => {
    setSelectedFaultId(fault.log_id)
    setPrefillQuestion(prompt)
  }, [])

  const handleCitationOpen = useCallback((newCitations, newScores = {}) => {
    setCitations(newCitations)
    setCitationScores(newScores)
    setDrawerOpen(true)
  }, [])

  const handleDrawerClose = useCallback(() => {
    setDrawerOpen(false)
  }, [])

  return (
    <div className="flex flex-col h-screen bg-slate-100 overflow-hidden">
      {/* Top nav bar */}
      <header className="flex items-center justify-between px-5 py-2.5 bg-white border-b border-slate-200 shrink-0 shadow-sm">
        <div className="flex items-center gap-3">
          {/* Logo mark */}
          <div className="w-7 h-7 rounded-lg bg-gradient-to-br from-violet-500 to-violet-800 flex items-center justify-center shadow">
            <span className="text-white text-xs font-extrabold tracking-tight">BD</span>
          </div>
          <div>
            <span className="text-sm font-bold text-slate-800">Building Diagnostics Assistant</span>
            <span className="ml-2 text-xs text-slate-400">Grounded BMS diagnostics</span>
          </div>
        </div>

        <div className="flex items-center gap-2">
          {USE_MOCK && (
            <span className="px-2 py-0.5 text-[10px] font-medium bg-amber-100 text-amber-700 rounded-full border border-amber-200">
              MOCK MODE
            </span>
          )}
          <button
            type="button"
            onClick={() => setDrawerOpen((v) => !v)}
            title={drawerOpen ? 'Hide citations' : 'Show citations'}
            className={cn(
              'flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-xs font-medium transition-colors',
              drawerOpen
                ? 'bg-violet-100 text-violet-700'
                : 'text-slate-500 hover:bg-slate-100 hover:text-slate-700',
            )}
          >
            {drawerOpen ? <PanelRightClose size={14} /> : <PanelRightOpen size={14} />}
            Citations
          </button>
        </div>
      </header>

      {/* Main three-panel area */}
      <div className="flex flex-1 min-h-0">
        {/* Left: Fault browser (fixed width) */}
        <div className="w-64 shrink-0 min-h-0">
          <FaultBrowser
            selectedFaultId={selectedFaultId}
            onFaultSelect={handleFaultSelect}
          />
        </div>

        {/* Centre: Chat panel (flex) */}
        <div className="flex-1 min-w-0 min-h-0">
          <ChatPanel
            prefillQuestion={prefillQuestion}
            onCitationOpen={handleCitationOpen}
          />
        </div>

        {/* Right: Citation drawer (collapsible) */}
        <div
          className={cn(
            'shrink-0 min-h-0 transition-all duration-200 overflow-hidden',
            drawerOpen ? 'w-72' : 'w-0',
          )}
        >
          {drawerOpen && (
            <CitationDrawer
              citations={citations}
              citationScores={citationScores}
              onClose={handleDrawerClose}
            />
          )}
        </div>
      </div>
    </div>
  )
}
