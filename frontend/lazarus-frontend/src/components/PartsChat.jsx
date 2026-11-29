
import { useEffect, useRef, useState } from 'react'
import { Badge, Button, Drawer, Group, Loader, Paper, Stack, Text, Textarea } from '@mantine/core'
import { IconArrowRight, IconTool } from '@tabler/icons-react'
import { api } from '../api.js'

const EXAMPLE = 'Need a driver-side window regulator for a Giulia.'
const EVER_OPENED = 'lazarus-clippy-greeted'

function Clippy({ opened, reducedMotion }) {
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

export default function PartsChat({ opened, onClose, onReview, reducedMotion, returnFocus, errorAlert }) {
  const [question, setQuestion] = useState('')
  const [messages, setMessages] = useState([])
  const [loading, setLoading] = useState(false)
  const [context, setContext] = useState(null)
  const feed = useRef(null)

  useEffect(() => {
    if (opened && feed.current) feed.current.scrollTop = feed.current.scrollHeight
  }, [opened, messages, loading])

  async function ask(text) {
    if (loading || !text.trim()) return
    setQuestion('')
    setLoading(true)
    setMessages((previous) => [...previous, { role: 'You', text: text.trim() }])
    try {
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
          <Textarea label="Ask a dealership question" placeholder="What would you like to check?" value={question} maxLength={300}
            minRows={2} maxRows={5} autosize onChange={(event) => setQuestion(event.currentTarget.value)} />
          <Button type="submit" w="fit-content" disabled={loading || !question.trim()} rightSection={<IconArrowRight size={16} aria-hidden="true" />}>Ask</Button>
        </Stack>
      </Stack>
    </Drawer>
  )
}
