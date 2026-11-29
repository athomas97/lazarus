import { useState } from 'react'
import { Alert, Badge, Button, Group, Paper, Stack, Text, Textarea, TextInput, Title } from '@mantine/core'
import { api, prepareAudienceDraft } from '../api.js'
import { smsBudget, smsBudgetLabel } from '../sms.js'
import { AsyncButton } from './common.jsx'

export default function AudienceComposer({ initial, onBack, onSaved, onCall }) {
  const [audience, setAudience] = useState(initial.audience ?? '')
  const [topic, setTopic] = useState(initial.topic ?? '')
  const [draft, setDraft] = useState(initial.draft ?? null)
  const [error, setError] = useState(initial.error ?? '')
  const [preparing, setPreparing] = useState(false)

  const budget = draft?.recipients.some((recipient) => recipient.channel === 'sms') ? smsBudget(draft.text) : null

  async function prepare(event) {
    event.preventDefault()
    if (preparing || !audience.trim() || !topic.trim()) return
    setPreparing(true)
    setError('')
    try {
      setDraft(await prepareAudienceDraft(audience.trim(), topic.trim()))
    } catch (err) {
      setError(err.message)
    } finally {
      setPreparing(false)
    }
  }

  return (
    <Stack gap="md">
      <Title order={3}>Draft new message</Title>
      {error && <Alert role="alert" color="red">{error}</Alert>}
      <Stack component="form" gap="sm" onSubmit={prepare}>
        <TextInput label="Who should receive it?" placeholder="Active leads, or Priya Shah and the parts team"
          value={audience} maxLength={300} disabled={preparing}
          onChange={(event) => { setAudience(event.currentTarget.value); setDraft(null) }} />
        <Textarea label="What should the message say?" placeholder="The dealership will open at 10 a.m. on Saturday."
          value={topic} maxLength={500} minRows={2} autosize disabled={preparing}
          onChange={(event) => { setTopic(event.currentTarget.value); setDraft(null) }} />
        <Group>
          <Button type="submit" loading={preparing} disabled={!audience.trim() || !topic.trim()}>Find recipients and draft</Button>
          <Button variant="subtle" onClick={onBack}>Back to chat</Button>
        </Group>
      </Stack>
      {draft && (
        <>
          <Stack gap="xs">
            <Text fw={650}>Send to · {draft.recipients.length}</Text>
            {draft.opted_out_count > 0 && <Text size="sm" c="dimmed">
              {draft.opted_out_count} opted-out {draft.opted_out_count === 1 ? 'contact excluded' : 'contacts excluded'}
            </Text>}
            {draft.recipients.length === 0 && <Text size="sm">No recipients for a written message.</Text>}
            {draft.recipients.map((recipient) => (
              <Paper key={recipient.kind + ':' + recipient.id} p="xs" withBorder>
                <Group justify="space-between">
                  <div><Text fw={600} size="sm">{recipient.name}</Text>
                    <Badge variant="light">{recipient.channel}</Badge></div>
                  <Button variant="subtle" size="compact-sm" aria-label={'Remove ' + recipient.name} onClick={() => {
                    setDraft((current) => ({
                      ...current, recipients: current.recipients.filter((item) => item !== recipient),
                    }))
                  }}>Remove</Button>
                </Group>
              </Paper>
            ))}
          </Stack>
          {draft.call_contacts?.length > 0 && <Stack gap="xs">
            <Text fw={650}>Call separately · {draft.call_contacts.length}</Text>
            {draft.call_contacts.map((contact) => (
              <Paper key={contact.customer_id} p="xs" withBorder>
                <Group justify="space-between">
                  <Text size="sm" fw={600}>{contact.name} · Phone</Text>
                  {contact.service_id && <Button variant="subtle" size="compact-sm"
                    onClick={() => onCall(contact.service_id)}>Open service call</Button>}
                </Group>
              </Paper>
            ))}
          </Stack>}
          {draft.recipients.length > 0 && <>
          <Textarea label="Message draft" description={budget && smsBudgetLabel(budget)} error={budget?.over || undefined} value={draft.text} maxLength={1000} minRows={4} autosize
            onChange={(event) => {
              const text = event.currentTarget.value
              setDraft((current) => ({ ...current, text }))
            }} />
          <AsyncButton variant="primary" disabled={preparing || !draft.recipients.length || !draft.text.trim() || budget?.over}
            onError={setError} onClick={async () => {
              setError('')
              const action = await api.saveAudienceDraft(draft.recipients, draft.text, draft.call_contacts)
              onSaved(action.action_id)
            }}>Submit draft for approval</AsyncButton>
          </>}
        </>
      )}
    </Stack>
  )
}
