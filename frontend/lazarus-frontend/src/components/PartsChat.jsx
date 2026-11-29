
import { useEffect, useRef, useState } from 'react'
import { Badge, Button, Drawer, Group, Loader, Paper, Stack, Text, Textarea, TextInput } from '@mantine/core'
import { IconArrowRight, IconTool } from '@tabler/icons-react'
import AudienceComposer from './AudienceComposer.jsx'
import { api, prepareAudienceDraft } from '../api.js'

const EXAMPLE = 'Need a driver-side window regulator for a Giulia.'
const EVER_OPENED = 'lazarus-clippy-greeted'

function audienceRequest(text) {
  if (/\bS\d{3,}\b/i.test(text)) return null
  const command = text.match(/^\s*(?:(?:please|can you|could you)\s+)*(?:draft|write|compose|send)\s+(?:(?:a|an|the)\s+)?(?:message|update|text|email)\b\s*(.*)$/is)
  if (!command) return null
  const tail = command[1].trim()
  const scope = tail.match(/^(?:to|for)\s+(.+)$/is)?.[1]
  if (!scope) {
    return { audience: '', topic: tail.replace(/^(?:(?:about|regarding|saying|that says)\s+|:\s*)/i, '') }
  }

  const separator = /\s+(?:about|regarding|saying|that says)\s+|\s*:\s*/i.exec(scope)
  if (separator) {
    return { audience: scope.slice(0, separator.index).trim(), topic: scope.slice(separator.index + separator[0].length).trim() }
  }

  const group = scope.match(/^((?:(?:all|the)\s+)*(?:(?:active|dead|cold|healthy|weak|flatlining|hot|pending)\s+)?(?:leads|customers)|(?:the\s+)?(?:sales|parts|service|management)\s+(?:team|staff))\b\s*(.*)$/is)
  if (group) {
    return { audience: group[1].trim(), topic: group[2].replace(/^(?:on\s+|[,.-]\s*)/i, '').trim() }
  }

  const missingAudience = scope.match(/^(?:all\s+)?((?:our|the|a)\s+(?:new\s+)?(?:discount|promotion|offer|sale).*)$/is)
  if (missingAudience) return { audience: '', topic: missingAudience[1] }
  return { audience: scope, topic: '' }
}

export function Clippy({ opened, reducedMotion }) {
  const [greet, setGreet] = useState(false)
  const greeted = useRef(false)
  useEffect(() => {
    if (!opened || greeted.current) return
    greeted.current = true
    try {
      if (sessionStorage.getItem(EVER_OPENED)) return
      sessionStorage.setItem(EVER_OPENED, '1')
    } catch { /* Greet once during the current visit. */ }
    if (!reducedMotion) {
      const frame = requestAnimationFrame(() => setGreet(true))
      return () => cancelAnimationFrame(frame)
    }
  }, [opened, reducedMotion])
  return (
    <span className={greet && !reducedMotion ? 'clippy clippy-greet' : 'clippy'} aria-hidden="true" onAnimationEnd={() => setGreet(false)}>
      <IconTool size={22} stroke={2.1} />
      <span className="clippy-eyes"><i /><i /></span>
    </span>
  )
}

export default function PartsChat({ audienceEnabled, opened, onClose, onReview, onCall, reducedMotion, returnFocus, errorAlert }) {
  const [composer, setComposer] = useState(null)
  const [question, setQuestion] = useState('')
  const [messages, setMessages] = useState([])
  const [loading, setLoading] = useState(false)
  const [context, setContext] = useState(null)
  const feed = useRef(null)
  const [directory, setDirectory] = useState(false)
  const [query, setQuery] = useState('')
  const [customers, setCustomers] = useState([])
  const [lookupStatus, setLookupStatus] = useState('')

  useEffect(() => {
    if (!opened || !directory) return
    let active = true
    const timer = setTimeout(() => {
      api.customers(query).then((result) => {
        if (active) { setCustomers(result); setLookupStatus(result.length ? '' : 'No matching customers.') }
      }).catch(() => { if (active) { setCustomers([]); setLookupStatus('Customer lookup is unavailable.') } })
    }, 180)
    return () => { active = false; clearTimeout(timer) }
  }, [opened, directory, query])

  function insertCustomer(id) {
    setQuestion([question, id].filter(Boolean).join(' ').slice(0, 300))
    setDirectory(false)
  }


  useEffect(() => {
    if (opened && feed.current) feed.current.scrollTop = feed.current.scrollHeight
  }, [opened, messages, loading])

  async function ask(text) {
    if (loading || !text.trim()) return
    setQuestion('')
    setLoading(true)
    setMessages((previous) => [...previous, { role: 'You', text: text.trim() }])
    try {
      const request = audienceEnabled && audienceRequest(text.trim())
      if (request) {
        setContext(null)
        try {
          const draft = request.audience && request.topic ? await prepareAudienceDraft(request.audience, request.topic) : null
          setComposer({ ...request, draft })
        } catch (err) {
          setComposer({ ...request, error: err.message })
        }
        return
      }
      const result = await api.askParts(text.trim(), context)
      setContext(result.context)
      setMessages((previous) => [...previous, { role: 'Clippy', text: result.answer, actionId: result.action_id }])
    } catch {
      setMessages((previous) => [...previous, { role: 'Clippy', text: 'I couldn’t complete that request. Try again in a moment.' }])
    } finally {
      setLoading(false)
    }
  }

  return (
    <Drawer opened={opened} onClose={onClose} returnFocus={returnFocus} keepMounted position="right" size="min(100vw, 480px)"
      closeButtonProps={{ 'aria-label': 'Close Ask Lazarus' }}
      overlayProps={{ style: { pointerEvents: opened ? undefined : 'none' } }}
      title={<Group gap="sm"><Clippy opened={opened} reducedMotion={reducedMotion} />Ask Lazarus</Group>}
      transitionProps={{ transition: 'fade', duration: reducedMotion ? 0 : 140 }}>
      <Stack className="assistant-chat" gap="md">
        {errorAlert}
        {composer ? (
          <AudienceComposer initial={composer} onCall={onCall} onBack={() => setComposer(null)} onSaved={(id) => {
            setComposer(null)
            onReview(id)
          }} />
        ) : <>
        {audienceEnabled && <Button variant="light" w="fit-content" onClick={() => setComposer({})}>Draft new message</Button>}
        <Button variant="default" w="fit-content" aria-expanded={directory} onClick={() => {
          setDirectory(!directory)
          if (!directory) { setCustomers([]); setLookupStatus('Loading customers…') }
        }}>Find customer</Button>
        {directory && <Stack gap="xs">
          <TextInput label="Name, phone, or customer ID" value={query} maxLength={80}
            onChange={(event) => { setQuery(event.currentTarget.value); setCustomers([]); setLookupStatus('Searching…') }} />
          {lookupStatus && <Text size="sm" role="status">{lookupStatus}</Text>}
          {customers.map((customer) => (
            <Paper key={customer.customer_id} withBorder p="sm">
              <Text fw={650}>{customer.name}</Text>
              <Text size="sm">{customer.customer_id}{customer.masked_phone && ' · ' + customer.masked_phone}</Text>
              <Group gap="xs">
                <Button size="compact-sm" variant="subtle" onClick={() => insertCustomer(customer.customer_id)}>Use in chat</Button>
                <Button size="compact-sm" variant="subtle" onClick={async () => {
                  try { await navigator.clipboard.writeText(customer.customer_id); setLookupStatus('Copied ' + customer.customer_id) }
                  catch { setLookupStatus('Could not copy. Select the customer ID to copy it manually.') }
                }}>Copy ID</Button>
              </Group>
              {customer.repairs.length > 1 && customer.repairs.map((repair) => (
                <Button key={repair.service_id} size="compact-sm" variant="subtle"
                  onClick={() => insertCustomer(customer.customer_id + ' ' + repair.service_id)}>
                  Use {repair.service_id} · {repair.vehicle}
                </Button>
              ))}
            </Paper>
          ))}
        </Stack>}
        {messages.length ? (
          <>
            <Button variant="subtle" size="sm" w="fit-content" disabled={loading} onClick={() => { setMessages([]); setContext(null); setQuestion('') }}>New chat</Button>
            <Stack gap="sm" ref={feed} className="assistant-feed" role="log" aria-label="Conversation">
              {messages.map(({ role, text, actionId }, index) => (
                <Paper p="md" key={index} className={role === 'You' ? 'chat-bubble chat-own' : 'chat-bubble'}>
                  <Group gap="xs" mb={4}><Text size="sm" fw={700}>{role}</Text>{actionId && <Badge variant="light">Draft</Badge>}</Group>
                  <Text style={{ whiteSpace: 'pre-wrap' }}>{text}</Text>
                  {actionId && <Button variant="subtle" mt="xs" rightSection={<IconArrowRight size={16} aria-hidden="true" />}
                    onClick={() => onReview(actionId)}>Review draft {actionId}</Button>}
                </Paper>
              ))}
              {loading && <Group role="status" gap="xs">{!reducedMotion && <Loader size="xs" />}<Text size="sm" c="dimmed">Checking records…</Text></Group>}
            </Stack>
          </>
        ) : (
          <Stack gap="xs">
            <Text c="dimmed">Ask about parts, repairs, leads, or approvals.</Text>
            <Button variant="default" w="fit-content" onClick={() => void ask(EXAMPLE)}>Find a window regulator for a Giulia</Button>
            <Button variant="default" w="fit-content" onClick={() => void ask('Draft a message for S102. The part will arrive in 2 days.')}>Draft an update for S102</Button>
          </Stack>
        )}
        <Stack component="form" gap="xs" onSubmit={(event) => { event.preventDefault(); void ask(question) }}>
          <Textarea aria-label="Message Clippy" placeholder="Message Clippy…" value={question} maxLength={300}
            minRows={2} maxRows={5} autosize onChange={(event) => setQuestion(event.currentTarget.value)}
            onKeyDown={(event) => {
              if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing) return
              event.preventDefault()
              event.currentTarget.form?.requestSubmit()
            }} />
          <Button type="submit" w="fit-content" disabled={loading || !question.trim()} rightSection={<IconArrowRight size={16} aria-hidden="true" />}>Ask</Button>
        </Stack>
        </>}
      </Stack>
    </Drawer>
  )
}
