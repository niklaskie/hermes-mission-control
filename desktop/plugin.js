/** Mission Control — provider-neutral Issues and Inbox pane for Hermes Desktop. */
import {
  atom,
  Codicon,
  COMPOSER_AREAS,
  GlyphSpinner,
  haptic,
  host,
  useMutation,
  useQuery,
  useQueryClient,
  useValue,
} from '@hermes/plugin-sdk'
import { useEffect, useState } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'

const ID = 'mission-control'
const POLL_MS = 30_000
const TASKS_KEY = [ID, 'tasks']
const INBOX_KEY = [ID, 'inbox']
const CONNECTORS_KEY = [ID, 'connectors']
const ISSUE_READ_VERSIONS_KEY = 'issueReadVersions.v1'
const ISSUE_SOURCES = ['all', 'multica', 'linear', 'notion']
const INBOX_SOURCES = ['all', 'buzz', 'linear', 'multica', 'notion']
const SETUP_SOURCES = ['multica', 'linear', 'notion', 'buzz']
const EMPTY_MAPPING = { title: '', status: '', assignee: '', priority: '', due_at: '', closed_values: [] }
const linkedContext = atom(null)
let ctx

const SOURCE_LABELS = {
  all: 'All',
  multica: 'Multica',
  linear: 'Linear',
  notion: 'Notion',
  buzz: 'Buzz',
  slack: 'Slack',
  discord: 'Discord',
}

// Reviewed, package-local monochrome marks. Inline SVG keeps the standalone
// Desktop plugin self-contained because remote Desktop installs copy plugin.js.
const PROVIDER_MARKS = {
  multica: {
    viewBox: '0 0 100 100',
    element: 'polygon',
    points: '45,62.1 45,100 55,100 55,62.1 81.8,88.9 88.9,81.8 62.1,55 100,55 100,45 62.1,45 88.9,18.2 81.8,11.1 55,37.9 55,0 45,0 45,37.9 18.2,11.1 11.1,18.2 37.9,45 0,45 0,55 37.9,55 11.1,81.8 18.2,88.9',
  },
  linear: {
    viewBox: '0 0 100 100',
    element: 'path',
    path: 'M1.225 61.523c-.223-.949.907-1.546 1.596-.857l36.513 36.512c.689.689.091 1.819-.857 1.597C20.052 94.452 5.548 79.949 1.225 61.523ZM.002 46.889a.97.97 0 0 0 .29.761L52.35 99.709a.97.97 0 0 0 .761.289 49.9 49.9 0 0 0 6.962-.926c.765-.157 1.03-1.096.478-1.648L2.576 39.449c-.552-.552-1.491-.286-1.648.478a49.9 49.9 0 0 0-.926 6.962ZM4.211 29.705a.98.98 0 0 0 .208 1.1l64.776 64.776a.98.98 0 0 0 1.1.208 50.2 50.2 0 0 0 5.185-2.684c.552-.328.637-1.087.183-1.541L8.436 24.337c-.454-.454-1.213-.369-1.541.183a50.2 50.2 0 0 0-2.684 5.185Zm8.448-11.631c-.37-.37-.393-.964-.044-1.354C21.779 6.459 35.111 0 49.952 0 77.593 0 100 22.407 100 50.048c0 14.841-6.459 28.173-16.72 37.338-.39.349-.984.326-1.354-.045L12.659 18.074Z',
  },
  notion: {
    viewBox: '0 0 24 24',
    element: 'path',
    path: 'M4.459 4.208c.746.606 1.026.56 2.428.466l13.215-.793c.28 0 .047-.28-.046-.326L17.86 1.968c-.42-.326-.981-.7-2.055-.607L3.01 2.295c-.466.046-.56.28-.374.466zm.793 3.08v13.904c0 .747.373 1.027 1.214.98l14.523-.84c.841-.046.935-.56.935-1.167V6.354c0-.606-.233-.933-.748-.887l-15.177.887c-.56.047-.747.327-.747.933zm14.337.745c.093.42 0 .84-.42.888l-.7.14v10.264c-.608.327-1.168.514-1.635.514-.748 0-.935-.234-1.495-.933l-4.577-7.186v6.952L12.21 19s0 .84-1.168.84l-3.222.186c-.093-.186 0-.653.327-.746l.84-.233V9.854L7.822 9.76c-.094-.42.14-1.026.793-1.073l3.456-.233 4.764 7.279v-6.44l-1.215-.139c-.093-.514.28-.887.747-.933zM1.936 1.035l13.31-.98c1.634-.14 2.055-.047 3.082.7l4.249 2.986c.7.513.934.653.934 1.213v16.378c0 1.026-.373 1.634-1.68 1.726l-15.458.934c-.98.047-1.448-.093-1.962-.747l-3.129-4.06c-.56-.747-.793-1.306-.793-1.96V2.667c0-.839.374-1.54 1.447-1.632z',
  },
  buzz: {
    viewBox: '0 0 512 512',
    element: 'path',
    path: 'M256 75 334 120v90l-78 45-78-45v-90zM178 210l78 45v90l-78 45-78-45v-90zM334 210l78 45v90l-78 45-78-45v-90zM256 300l78 45v90l-78 45-78-45v-90z',
  },
}

const CATEGORY_COLORS = {
  backlog: 'var(--ui-text-quaternary)',
  unstarted: 'var(--ui-text-tertiary)',
  started: 'var(--ui-warning)',
  completed: 'var(--ui-success, var(--ui-accent))',
  canceled: 'var(--ui-text-quaternary)',
  unknown: 'var(--ui-text-quaternary)',
}

function errorMessage(error) {
  return error?.message || String(error || 'Unknown error')
}

function safePath(value) {
  return encodeURIComponent(String(value || ''))
}

function issueReadKey(task) {
  return `${task.source}:${task.connection_id || ''}:${task.id}`
}

function seedIssueReadVersions(tasks) {
  return {
    seeded: true,
    versions: Object.fromEntries(tasks.map(task => [issueReadKey(task), task.updated_at])),
  }
}

function issueIsUnread(task, state) {
  return Boolean(state.seeded && state.versions?.[issueReadKey(task)] !== task.updated_at)
}

function primaryMissionRest(path, opts = {}) {
  if (!window.hermesDesktop?.api) throw new Error('Hermes desktop bridge unavailable')
  const suffix = path.startsWith('/') ? path : `/${path}`
  if (suffix.split(/[?#]/, 1)[0].split('/').includes('..')) throw new Error('Mission Control API path is invalid')
  return window.hermesDesktop.api({
    path: `/api/plugins/${ID}${suffix}`,
    method: opts.method,
    body: opts.body,
    timeoutMs: opts.timeoutMs,
    profile: null,
  })
}

function relativeTimestamp(value) {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  const minutes = Math.round((date.getTime() - Date.now()) / 60_000)
  const formatter = new Intl.RelativeTimeFormat(navigator.language || 'en', { numeric: 'auto' })
  if (Math.abs(minutes) < 60) return formatter.format(minutes, 'minute')
  const hours = Math.round(minutes / 60)
  if (Math.abs(hours) < 24) return formatter.format(hours, 'hour')
  return formatter.format(Math.round(hours / 24), 'day')
}

function dueLabel(value) {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return String(value)
  return new Intl.DateTimeFormat(navigator.language || 'en', { day: '2-digit', month: 'short' }).format(date)
}

function displayIssueId(value) {
  const id = String(value || '').trim()
  if (!id) return '—'
  return id.length > 12 ? id.slice(0, 8) : id
}

function createdLabel(value) {
  if (!value) return 'Created —'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return 'Created —'
  const currentYear = new Date().getFullYear()
  const options = date.getFullYear() === currentYear
    ? { month: 'short', day: 'numeric' }
    : { month: 'short', day: 'numeric', year: 'numeric' }
  return `Created ${new Intl.DateTimeFormat(navigator.language || 'en', options).format(date)}`
}

function serializeTaskContext(context) {
  const task = context?.task || {}
  const lines = [
    `<mission_control_task_context source="${task.source || ''}">`,
    `ID: ${task.key || task.id || ''}`,
    `Title: ${task.title || ''}`,
    `Status: ${task.status?.label || ''}`,
    `Created by: ${task.creator?.name || 'Unknown'}`,
    `Assignee: ${task.assignee?.name || 'Unassigned'}`,
    `Due date: ${task.due_at || 'None'}`,
    `Priority: ${task.priority?.label || 'None'}`,
    `Project: ${task.container?.name || 'Unknown'}`,
    `Source: ${task.source || ''}`,
    `Connection: ${task.connection_name || task.connection_id || 'Default'}`,
    `URL: ${context?.source_url || task.url || ''}`,
    '',
    'Description:',
    context?.description || 'No description.',
  ]
  for (const section of context?.sections || []) {
    lines.push('', `${section.title || 'Details'}:`)
    for (const entry of section.entries || []) {
      const meta = [entry.author, entry.created_at].filter(Boolean).join(' · ')
      lines.push(`- ${meta ? `[${meta}] ` : ''}${entry.text || ''}`)
    }
  }
  if (context?.truncated) lines.push('', '[Context was truncated by the connector.]')
  lines.push('</mission_control_task_context>')
  return lines.join('\n')
}

function LinkedTaskBanner() {
  const context = useValue(linkedContext)
  if (!context?.task) return null
  return jsxs('div', {
    className: 'mx-3 mb-2 flex items-center gap-2 rounded-lg border border-(--ui-accent) px-2.5 py-2',
    style: { backgroundColor: 'color-mix(in srgb, var(--ui-accent) 8%, transparent)' },
    children: [
      jsx(Codicon, { name: 'link', className: 'text-(--ui-accent)' }),
      jsxs('div', {
        className: 'min-w-0 flex-1',
        children: [
          jsx('div', {
            className: 'text-[0.5625rem] font-semibold uppercase tracking-wide text-(--ui-accent)',
            children: `${SOURCE_LABELS[context.task.source] || context.task.source} · ${context.task.connection_name || 'Default'} · ${context.task.key || context.task.id}`,
          }),
          jsx('div', { className: 'truncate text-[0.6875rem] text-(--ui-text-tertiary)', children: context.task.title }),
        ],
      }),
      jsx('button', {
        type: 'button',
        title: 'Remove context',
        onClick: () => linkedContext.set(null),
        className: 'flex size-6 items-center justify-center rounded-md hover:bg-(--chrome-action-hover)',
        children: jsx(Codicon, { name: 'close' }),
      }),
    ],
  })
}

function MissionControlIcon() {
  return jsx('svg', {
    role: 'img',
    'aria-label': 'Mission Control',
    viewBox: '0 0 20 20',
    className: 'size-4 shrink-0 text-(--ui-accent)',
    fill: 'none',
    stroke: 'currentColor',
    strokeWidth: 1.4,
    children: [
      jsx('rect', { x: 1.5, y: 2, width: 7.5, height: 6, rx: 1.2 }),
      jsx('rect', { x: 11, y: 2, width: 7.5, height: 6, rx: 1.2 }),
      jsx('rect', { x: 1.5, y: 10, width: 17, height: 8, rx: 1.2 }),
    ],
  })
}

function HermesMark() {
  return jsx('span', {
    'aria-hidden': true,
    className: 'text-[0.75rem] leading-none',
    children: '⚕',
  })
}

function SourceMark({ source, compact = false }) {
  const mark = PROVIDER_MARKS[source]
  const label = SOURCE_LABELS[source] || source
  return jsx('span', {
    title: label,
    className: `flex ${compact ? 'size-4' : 'size-6'} shrink-0 items-center justify-center rounded-md bg-(--ui-bg-tertiary) text-(--ui-text-primary)`,
    children: mark ? jsx('svg', {
      role: 'img',
      'aria-label': `${label} provider`,
      viewBox: mark.viewBox,
      className: compact ? 'size-3' : 'size-4',
      children: jsx(mark.element, { d: mark.path, points: mark.points, fill: 'currentColor' }),
    }) : jsx('svg', {
      role: 'img',
      'aria-label': `${label} provider`,
      viewBox: '0 0 24 24',
      className: compact ? 'size-3' : 'size-4',
      children: jsx('circle', { cx: 12, cy: 12, r: 9, fill: 'none', stroke: 'currentColor', strokeWidth: 2 }),
    }),
  })
}

function personInitials(name) {
  const words = String(name || '').trim().split(/\s+/).filter(Boolean)
  if (!words.length) return '?'
  return words.slice(0, 2).map(word => Array.from(word)[0] || '').join('').toLocaleUpperCase()
}

function PersonAvatar({ person, compact = false }) {
  const avatarUrl = person?.avatar_url ? String(person.avatar_url) : ''
  const [failedUrl, setFailedUrl] = useState('')
  const showImage = Boolean(avatarUrl && failedUrl !== avatarUrl)
  return jsxs('span', {
    className: `relative flex ${compact ? 'size-5 text-[0.5rem]' : 'size-6 text-[0.5625rem]'} shrink-0 items-center justify-center overflow-hidden rounded-full border border-(--ui-stroke-secondary) bg-(--ui-bg-tertiary) font-semibold text-(--ui-text-secondary)`,
    'aria-hidden': true,
    children: [
      personInitials(person?.name),
      showImage && jsx('img', {
        src: avatarUrl,
        alt: '',
        loading: 'lazy',
        referrerPolicy: 'no-referrer',
        onError: () => setFailedUrl(avatarUrl),
        className: 'absolute inset-0 size-full object-cover',
      }),
    ],
  })
}

function AssignedBy({ person }) {
  return jsxs('div', {
    className: 'flex min-w-0 items-center gap-2',
    children: [
      jsx(PersonAvatar, { person }),
      jsxs('div', { className: 'min-w-0', children: [
        jsx('div', { className: 'text-[0.5625rem] uppercase tracking-wide text-(--ui-text-quaternary)', children: 'Assigned by' }),
        jsx('div', { className: 'truncate text-[0.6875rem] text-(--ui-text-secondary)', children: person?.name || 'Unknown' }),
      ] }),
    ],
  })
}

function AssignedByInline({ person }) {
  return jsxs('div', {
    className: 'flex min-w-0 max-w-32 items-center gap-1.5',
    title: `Assigned by ${person?.name || 'Unknown'}`,
    children: [
      jsx(PersonAvatar, { person, compact: true }),
      jsxs('span', { className: 'truncate text-[0.5625rem] text-(--ui-text-quaternary)', children: [
        'Assigned by ',
        jsx('strong', { className: 'font-medium text-(--ui-text-secondary)', children: person?.name || 'Unknown' }),
      ] }),
    ],
  })
}

function FilterMenu({ label, value, defaultValue = 'all', options, onChange }) {
  const [open, setOpen] = useState(false)
  const selected = options.find(option => option.id === value)
  return jsxs('div', {
    className: 'relative ml-auto',
    children: [
      jsxs('button', {
        type: 'button',
        title: label,
        'aria-label': label,
        'aria-expanded': open,
        'aria-haspopup': 'menu',
        onClick: () => setOpen(current => !current),
        className: `flex h-7 items-center gap-1.5 rounded-md border px-2 text-[0.625rem] ${value !== defaultValue ? 'border-(--ui-accent) text-(--ui-accent)' : 'border-transparent text-(--ui-text-tertiary) hover:bg-(--chrome-action-hover)'}`,
        children: [
          jsx(Codicon, { name: 'filter', 'aria-hidden': true }),
          value !== defaultValue && jsx('span', { className: 'max-w-24 truncate', children: selected?.label || value }),
        ],
      }),
      open && jsx('div', {
        role: 'menu',
        className: 'absolute right-0 z-20 min-w-40 rounded-lg border border-(--ui-stroke-secondary) bg-(--ui-bg-primary) p-1 shadow-lg',
        style: { top: '4.5rem' },
        children: options.map(option => jsx('button', {
          type: 'button',
          role: 'menuitemradio',
          'aria-checked': value === option.id,
          onClick: () => {
            onChange(option.id)
            setOpen(false)
          },
          className: `flex h-8 w-full items-center gap-2 rounded-md px-2 text-left text-[0.625rem] ${value === option.id ? 'bg-(--ui-bg-tertiary) text-(--ui-text-primary)' : 'text-(--ui-text-secondary) hover:bg-(--chrome-action-hover)'}`,
          children: [
            option.icon,
            jsx('span', { className: 'min-w-0 flex-1 truncate', children: option.label }),
            value === option.id && jsx(Codicon, { name: 'check', className: 'text-(--ui-accent)', 'aria-hidden': true }),
          ],
        }, option.id)),
      }),
    ],
  })
}

function ProviderFilterMenu({ value, onChange }) {
  const options = ISSUE_SOURCES.map(source => ({
    id: source,
    label: source === 'all' ? 'All sources' : SOURCE_LABELS[source],
    icon: source === 'all' ? jsx(Codicon, { name: 'layers', 'aria-hidden': true }) : jsx(SourceMark, { source, compact: true }),
  }))
  return jsx(FilterMenu, { label: 'Filter issues', value, options, onChange })
}

function StatusSelect({ task, disabled, onChange }) {
  const options = task.status_options || []
  return jsx('select', {
    value: task.status?.id || '',
    disabled: disabled || options.length === 0,
    title: 'Change provider status',
    onClick: event => event.stopPropagation(),
    onChange: event => onChange(event.target.value),
    className: 'h-6 max-w-32 rounded-md border border-(--ui-stroke-secondary) bg-transparent px-1.5 text-[0.625rem] disabled:opacity-60',
    style: { color: CATEGORY_COLORS[task.status?.category] || CATEGORY_COLORS.unknown },
    children: options.map(option => jsx('option', { value: option.id, children: option.label }, option.id)),
  })
}

function MetadataItem({ label, value }) {
  return jsxs('div', { className: 'min-w-0', children: [
    jsx('div', { className: 'text-[0.5625rem] uppercase tracking-wide text-(--ui-text-quaternary)', children: label }),
    jsx('div', { className: 'truncate text-[0.6875rem] text-(--ui-text-secondary)', children: value || '—' }),
  ] })
}

function TaskRow({ task, selected, unread, statusPending, onSelect, onStatus, onRead }) {
  const issueId = task.key || displayIssueId(task.id)
  return jsxs('article', {
    role: 'button',
    tabIndex: 0,
    onClick: () => onSelect(task),
    onKeyDown: event => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault()
        onSelect(task)
      }
    },
    className: `mx-2 mt-2 cursor-pointer rounded-xl border p-3 outline-none transition-colors ${selected ? 'border-(--ui-accent)' : 'border-(--ui-stroke-secondary) hover:bg-(--chrome-action-hover)'}`,
    children: [
      jsxs('div', { className: 'flex items-start gap-2', children: [
        jsx(SourceMark, { source: task.source }),
        jsxs('div', {
          className: 'flex min-w-0 flex-1 items-center gap-1.5 pt-0.5',
          title: [task.connection_name, task.container?.name].filter(Boolean).join(' · '),
          children: [
            jsx('span', { className: 'shrink-0 text-[0.625rem] font-semibold text-(--ui-text-secondary)', children: issueId }),
            jsx('span', { className: 'text-[0.5625rem] text-(--ui-text-quaternary)', children: '·' }),
            jsx('span', { className: 'truncate text-[0.625rem] text-(--ui-text-quaternary)', children: task.container?.name || 'No project' }),
          ],
        }),
        unread && jsx('span', { className: 'mt-1 size-2 shrink-0 rounded-full bg-(--ui-accent)', title: 'New issue activity' }),
        jsx('span', { className: 'shrink-0 pt-0.5 text-[0.5625rem] text-(--ui-text-quaternary)', children: createdLabel(task.created_at) }),
      ] }),
      jsx('div', { className: 'mt-2 line-clamp-2 text-[0.75rem] font-semibold leading-[1.1rem]', children: task.title }),
      task.description_preview && jsx('div', { className: 'mt-1 line-clamp-2 text-[0.625rem] leading-4 text-(--ui-text-quaternary)', children: task.description_preview }),
      jsxs('div', {
        className: 'mt-3 flex flex-wrap items-center gap-2 border-t border-(--ui-stroke-secondary) pt-2.5',
        children: [
          jsx(StatusSelect, {
            task,
            disabled: statusPending,
            onChange: statusId => onStatus(task, statusId),
          }),
          jsx(AssignedByInline, { person: task.creator }),
          jsx('span', { className: 'text-[0.625rem] text-(--ui-text-tertiary)', children: task.priority?.label || 'No priority' }),
          jsxs('span', { className: 'inline-flex items-center gap-1 text-[0.625rem] text-(--ui-text-tertiary)', children: [jsx(Codicon, { name: 'calendar' }), task.due_at ? dueLabel(task.due_at) : '—'] }),
          unread && jsx('button', { type: 'button', title: 'Read in Mission Control', 'aria-label': 'Read in Mission Control', onClick: event => { event.stopPropagation(); onRead(task) }, className: 'ml-auto flex h-6 items-center gap-1 rounded-md border border-(--ui-stroke-secondary) px-2 text-[0.5625rem]', children: [jsx(HermesMark, {}), 'Read'] }),
        ],
      }),
    ],
  })
}

function ProviderErrors({ errors }) {
  const entries = Object.entries(errors || {})
  if (!entries.length) return null
  return jsx('div', {
    className: 'shrink-0 space-y-1 px-2 pt-2',
    children: entries.map(([key, message]) => {
      const [source, connectionName] = key.split(':', 2)
      const label = [SOURCE_LABELS[source] || source, connectionName].filter(Boolean).join(' · ')
      return jsxs('div', {
        className: 'rounded-md border border-(--ui-error) px-2 py-1.5 text-[0.625rem] text-(--ui-text-secondary)',
        children: [jsx('strong', { children: `${label}: ` }), String(message)],
      }, key)
    }),
  })
}

function TaskDetail({ task, contextQuery, unread, statusPending, onBack, onLink, onStatus, onRead }) {
  const context = contextQuery.data
  return jsxs('div', {
    className: 'flex min-h-0 flex-1 flex-col',
    children: [
      jsxs('header', {
        className: 'flex shrink-0 items-center gap-2 border-b border-(--ui-stroke-secondary) px-2 py-2',
        children: [
          jsx('button', { type: 'button', onClick: onBack, className: 'flex size-7 items-center justify-center rounded-md hover:bg-(--chrome-action-hover)', children: jsx(Codicon, { name: 'arrow-left' }) }),
          jsx(SourceMark, { source: task.source }),
          jsx('span', { className: 'text-[0.625rem] font-semibold text-(--ui-text-quaternary)', children: [task.connection_name, task.key || task.id].filter(Boolean).join(' · ') }),
        ],
      }),
      contextQuery.isLoading && jsxs('div', { className: 'flex flex-1 items-center justify-center gap-2 text-[0.6875rem] text-(--ui-text-quaternary)', children: [jsx(GlyphSpinner, {}), 'Loading context…'] }),
      contextQuery.error && jsx('div', { className: 'm-3 rounded-md border border-(--ui-error) p-2 text-[0.6875rem]', children: errorMessage(contextQuery.error) }),
      context && jsx('div', {
        className: 'min-h-0 flex-1 overflow-y-auto p-3',
        children: [
          jsx('h2', { className: 'text-[0.875rem] font-semibold leading-5', children: task.title }),
          jsxs('div', { className: 'mt-3 flex flex-wrap items-center gap-2', children: [
            jsx(StatusSelect, { task, disabled: statusPending, onChange: statusId => onStatus(task, statusId) }),
            jsx('span', { className: 'text-[0.625rem] text-(--ui-text-tertiary)', children: task.priority?.label || 'No priority' }),
          ] }),
          jsx('div', { className: 'mt-4 grid grid-cols-2 gap-x-3 gap-y-3 rounded-lg border border-(--ui-stroke-secondary) p-3', children: [
            jsx('div', { className: 'col-span-2', children: jsx(AssignedBy, { person: task.creator }) }),
            jsx(MetadataItem, { label: 'Due date', value: task.due_at ? dueLabel(task.due_at) : null }),
            jsx(MetadataItem, { label: 'Priority', value: task.priority?.label }),
            jsx(MetadataItem, { label: 'Project', value: task.container?.name }),
            jsx(MetadataItem, { label: 'Source', value: SOURCE_LABELS[task.source] || task.source }),
            jsx(MetadataItem, { label: 'Connection', value: task.connection_name || task.connection_id }),
          ] }),
          jsx('h3', { className: 'mt-4 text-[0.625rem] font-semibold uppercase tracking-wide text-(--ui-text-tertiary)', children: 'Description' }),
          jsx('div', { className: 'mt-2 whitespace-pre-wrap text-[0.6875rem] leading-[1.1rem] text-(--ui-text-secondary)', children: context.description || 'No description.' }),
          ...(context.sections || []).map(section => jsxs('section', {
            className: 'mt-5',
            children: [
              jsx('h3', { className: 'text-[0.625rem] font-semibold uppercase tracking-wide text-(--ui-text-tertiary)', children: section.title }),
              jsx('div', { className: 'mt-2 space-y-2', children: (section.entries || []).map((entry, index) => jsxs('article', {
                className: 'rounded-lg border border-(--ui-stroke-secondary) p-2.5',
                children: [
                  (entry.author || entry.created_at) && jsx('div', { className: 'text-[0.5625rem] text-(--ui-text-quaternary)', children: [entry.author, entry.created_at].filter(Boolean).join(' · ') }),
                  jsx('div', { className: 'mt-1 whitespace-pre-wrap text-[0.6875rem] text-(--ui-text-secondary)', children: entry.text }),
                ],
              }, `${section.title}:${index}`)) }),
            ],
          }, section.title)),
          context.truncated && jsx('div', { className: 'mt-4 text-[0.625rem] text-(--ui-warning)', children: 'The connector truncated long content.' }),
        ],
      }),
      context && jsxs('footer', {
        className: 'flex shrink-0 gap-2 border-t border-(--ui-stroke-secondary) p-2',
        children: [
          unread && jsx('button', { type: 'button', onClick: () => onRead(task), className: 'flex h-7 items-center justify-center gap-1.5 rounded-md border border-(--ui-stroke-secondary) px-2 text-[0.625rem]', children: [jsx(HermesMark, {}), 'Read'] }),
          jsx('button', { type: 'button', onClick: onLink, className: 'flex h-7 flex-1 items-center justify-center gap-1.5 rounded-md bg-(--ui-accent) px-2 text-[0.625rem] font-semibold text-(--ui-bg-primary)', children: [jsx(Codicon, { name: 'link' }), 'Attach to chat'] }),
        ],
      }),
    ],
  })
}

function ConnectorCard({ connector, onDone }) {
  const queryClient = useQueryClient()
  const connectionId = connector.connection_id
  const updatesExisting = Boolean(connectionId && connector.config_source !== 'cli')
  const [editing, setEditing] = useState(!connector.configured)
  const [token, setToken] = useState('')
  const [serverUrl, setServerUrl] = useState('')
  const [workspaceId, setWorkspaceId] = useState('')
  const [dataSourceId, setDataSourceId] = useState('')
  const [dataSources, setDataSources] = useState([])
  const [schema, setSchema] = useState(null)
  const [mapping, setMapping] = useState(() => ({ ...EMPTY_MAPPING, closed_values: [] }))
  const [buzzChannels, setBuzzChannels] = useState(connector.config_summary?.channels || [])
  const [selectedBuzzChannels, setSelectedBuzzChannels] = useState(connector.config_summary?.channel_ids || [])
  const [selectedBuzzEvents, setSelectedBuzzEvents] = useState(connector.config_summary?.event_types || [])
  const invalidate = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: CONNECTORS_KEY }),
      queryClient.invalidateQueries({ queryKey: TASKS_KEY }),
      queryClient.invalidateQueries({ queryKey: INBOX_KEY }),
    ])
  }
  const connect = useMutation({
    mutationFn: body => ctx.rest(
      updatesExisting ? `/connectors/${connector.id}/connections/${safePath(connectionId)}` : `/connectors/${connector.id}/connections`,
      { method: updatesExisting ? 'PUT' : 'POST', body },
    ),
    onSuccess: async () => {
      setToken('')
      setServerUrl('')
      setWorkspaceId('')
      setDataSourceId('')
      setDataSources([])
      setSchema(null)
      setMapping({ ...EMPTY_MAPPING, closed_values: [] })
      setBuzzChannels([])
      setEditing(false)
      onDone?.()
      haptic('success')
      await invalidate()
    },
    onError: error => host.notify({ kind: 'error', message: `${connector.display_name}: ${errorMessage(error)}` }),
  })
  const removeConnection = useMutation({
    mutationFn: () => ctx.rest(`/connectors/${connector.id}/connections/${safePath(connectionId)}`, { method: 'DELETE' }),
    onSuccess: async () => {
      setEditing(true)
      await invalidate()
    },
    onError: error => host.notify({ kind: 'error', message: `${connector.display_name}: ${errorMessage(error)}` }),
  })
  const toggleEnabled = useMutation({
    mutationFn: enabled => ctx.rest(`/connectors/${connector.id}/connections/${safePath(connectionId)}/enabled`, { method: 'PUT', body: { enabled } }),
    onSuccess: invalidate,
    onError: error => host.notify({ kind: 'error', message: `${connector.display_name}: ${errorMessage(error)}` }),
  })
  const inspect = useMutation({
    mutationFn: selectedId => ctx.rest('/connectors/notion/inspect', { method: 'POST', body: { token, data_source_id: selectedId || dataSourceId } }),
    onSuccess: result => {
      setDataSourceId(result.data_source_id || dataSourceId)
      setSchema(result)
      const suggested = result.suggested_mapping || {}
      setMapping(result.task_like
        ? { ...EMPTY_MAPPING, closed_values: [], ...suggested }
        : { ...EMPTY_MAPPING, title: suggested.title || '', closed_values: [] })
    },
    onError: error => host.notify({ kind: 'error', message: `Notion: ${errorMessage(error)}` }),
  })
  const discover = useMutation({
    mutationFn: () => ctx.rest('/connectors/notion/discover', { method: 'POST', body: { token } }),
    onSuccess: result => {
      const sources = result.data_sources || []
      setDataSources(sources)
      setDataSourceId(sources.length === 1 ? sources[0].id : '')
      setSchema(null)
      if (sources.length === 1) inspect.mutate(sources[0].id)
      if (!sources.length) {
        host.notify({ kind: 'warning', message: 'Notion: No accessible data sources found' })
      }
    },
    onError: error => host.notify({ kind: 'error', message: `Notion: ${errorMessage(error)}` }),
  })

  const discoverBuzz = useMutation({
    mutationFn: () => ctx.rest('/connectors/buzz/discover'),
    onSuccess: result => {
      const channels = result.channels || []
      setBuzzChannels(channels)
      setSelectedBuzzChannels(current => current.filter(id => channels.some(channel => channel.id === id)))
    },
    onError: error => host.notify({ kind: 'error', message: `Buzz: ${errorMessage(error)}` }),
  })

  const properties = schema?.properties || []
  const propertyOptions = (types, optional = false) => [
    optional && jsx('option', { value: '', children: 'Do not use' }, 'none'),
    ...properties.filter(item => types.includes(item.type)).map(item => jsx('option', { value: item.id, children: `${item.name} (${item.type})` }, item.id)),
  ].filter(Boolean)
  const mappingLabel = reference => properties.find(item => item.id === reference || item.name === reference)?.name || reference || '—'

  const baseBody = connector.id === 'buzz'
    ? { channel_ids: selectedBuzzChannels, event_types: selectedBuzzEvents }
    : connector.id === 'multica'
      ? { server_url: serverUrl, workspace_id: workspaceId, token }
      : connector.id === 'linear'
        ? { token }
        : { token, data_source_id: dataSourceId, mapping }
  const notionDraftReady = Boolean(
    token && dataSourceId && schema?.task_like && mapping.title && mapping.status && mapping.assignee && (mapping.closed_values || []).length,
  )
  const draftReady = connector.id === 'buzz'
    ? selectedBuzzChannels.length > 0 && selectedBuzzEvents.length > 0
    : connector.id === 'multica'
      ? Boolean(serverUrl && workspaceId && token)
      : connector.id === 'linear' ? Boolean(token) : notionDraftReady
  const account = connector.account_summary || {}
  const identityParts = [
    account.user?.name,
    connector.id === 'notion' ? account.data_source?.name : account.workspace?.name,
  ].filter(Boolean)
  const toggleBuzzSelection = (setter, value) => setter(current => current.includes(value) ? current.filter(item => item !== value) : [...current, value])
  return jsxs('section', {
    className: 'rounded-xl border border-(--ui-stroke-secondary) p-3',
    children: [
      jsxs('div', { className: 'flex items-center gap-2', children: [
        jsx(SourceMark, { source: connector.id }),
        jsx('strong', { className: 'min-w-0 truncate text-[0.75rem]', children: connector.configured ? connector.connection_name || 'Connected account' : `New ${connector.display_name} account` }),
        jsx('span', {
          className: 'ml-auto rounded-full px-2 py-0.5 text-[0.5625rem] font-semibold',
          style: {
            backgroundColor: connector.enabled && connector.healthy
              ? 'color-mix(in srgb, var(--ui-accent) 18%, transparent)'
              : connector.configured && connector.enabled
                ? 'color-mix(in srgb, var(--ui-error) 14%, transparent)'
                : 'var(--ui-bg-tertiary)',
            color: connector.enabled && connector.healthy
              ? 'var(--ui-accent)'
              : connector.configured && connector.enabled ? 'var(--ui-error)' : 'var(--ui-text-quaternary)',
          },
          children: connector.disconnected ? 'Disconnected' : connector.configured ? (connector.enabled ? (connector.healthy ? 'Connected' : 'Error') : 'Inactive') : 'Not connected',
        }),
      ] }),
      connector.error && jsx('div', { className: 'mt-2 text-[0.625rem] text-(--ui-error)', children: connector.error }),
      connector.configured && jsxs('div', { className: 'mt-3 rounded-lg border p-2.5', style: {
        borderColor: connector.enabled ? 'var(--ui-accent)' : 'var(--ui-stroke-secondary)',
        backgroundColor: connector.enabled ? 'color-mix(in srgb, var(--ui-accent) 8%, transparent)' : 'var(--ui-bg-tertiary)',
      }, children: [
        jsx('div', { className: 'text-[0.5625rem] font-semibold uppercase tracking-wide', style: { color: connector.enabled ? 'var(--ui-accent)' : 'var(--ui-text-quaternary)' }, children: connector.disconnected ? 'Disconnected connection' : connector.enabled ? 'Active connection' : 'Inactive connection' }),
        jsx('div', { className: 'mt-1 text-[0.75rem] font-semibold text-(--ui-text-primary)', children: identityParts.join(' · ') || 'Connected account' }),
        jsx('div', { className: 'mt-0.5 text-[0.5625rem] text-(--ui-text-quaternary)', children: connector.id === 'buzz' ? 'Uses the existing Buzz CLI identity' : connector.config_source === 'cli' ? 'Connected via Multica CLI' : 'Connected with saved API key' }),
      ] }),
      connector.id === 'notion' && connector.config_summary && jsxs('div', { className: 'mt-2 rounded-md border border-(--ui-stroke-secondary) p-2 text-[0.625rem] text-(--ui-text-tertiary)', children: [
        jsx('div', { className: 'font-semibold text-(--ui-text-secondary)', children: `Saved data source: ${connector.config_summary.data_source_name || connector.config_summary.data_source_id}` }),
        jsx('div', { className: 'mt-1', children: ['title', 'status', 'assignee', 'priority', 'due_at'].map(key => `${key}: ${connector.config_summary.mapping?.[key] || '—'}`).join(' · ') }),
      ] }),
      connector.id === 'buzz' && connector.config_summary && jsxs('div', { className: 'mt-2 rounded-md border border-(--ui-stroke-secondary) p-2 text-[0.625rem] text-(--ui-text-tertiary)', children: [
        jsx('div', { className: 'font-semibold text-(--ui-text-secondary)', children: `Selected channels: ${(connector.config_summary.channels || []).map(channel => channel.name).join(', ') || connector.config_summary.channel_ids?.join(', ')}` }),
        jsx('div', { className: 'mt-1', children: `Events: ${(connector.config_summary.event_types || []).map(value => value === 'reply' ? 'Direct replies' : 'Mentions').join(', ')}` }),
      ] }),
      connector.id === 'multica' && connector.config_source === 'cli' && jsx('div', { className: 'mt-2 text-[0.625rem] text-(--ui-text-quaternary)', children: 'Removing this connection only disconnects it from Mission Control. Your external Multica CLI credentials stay untouched.' }),
      editing && jsxs('div', { className: 'mt-3 space-y-2', children: [
        !connector.configured && jsx('div', { className: 'text-[0.625rem] text-(--ui-text-tertiary)', children: connector.id === 'buzz' ? 'Choose exactly which Buzz channels and events enter Inbox.' : `Add an API key to connect ${connector.display_name}.` }),
        connector.id === 'multica' && jsx('input', { type: 'url', value: serverUrl, onChange: event => setServerUrl(event.target.value), placeholder: 'Multica server URL', className: 'h-8 w-full rounded-md border border-(--ui-stroke-secondary) bg-transparent px-2 text-[0.6875rem]' }),
        connector.id === 'multica' && jsx('input', { value: workspaceId, onChange: event => setWorkspaceId(event.target.value), placeholder: 'Workspace ID', className: 'h-8 w-full rounded-md border border-(--ui-stroke-secondary) bg-transparent px-2 text-[0.6875rem]' }),
        connector.id !== 'buzz' && jsx('input', { type: 'password', autoComplete: 'off', value: token, onChange: event => setToken(event.target.value), placeholder: connector.id === 'multica' ? 'Multica API key' : connector.id === 'linear' ? 'Linear API key' : 'Notion Personal Access Token', className: 'h-8 w-full rounded-md border border-(--ui-stroke-secondary) bg-transparent px-2 text-[0.6875rem]' }),
        connector.id === 'buzz' && jsx('button', { type: 'button', disabled: discoverBuzz.isPending, onClick: () => discoverBuzz.mutate(), className: 'h-7 rounded-md border border-(--ui-stroke-secondary) px-2 text-[0.625rem] disabled:opacity-50', children: discoverBuzz.isPending ? 'Loading…' : 'Load Buzz channels' }),
        connector.id === 'buzz' && buzzChannels.length > 0 && jsxs('div', { className: 'space-y-2 rounded-md border border-(--ui-stroke-secondary) p-2', children: [
          jsx('div', { className: 'text-[0.625rem] font-semibold', children: 'Channels' }),
          ...buzzChannels.map(channel => jsxs('label', { className: 'flex items-center gap-2 text-[0.625rem]', children: [
            jsx('input', { type: 'checkbox', checked: selectedBuzzChannels.includes(channel.id), onChange: () => toggleBuzzSelection(setSelectedBuzzChannels, channel.id) }),
            channel.name,
          ] }, channel.id)),
          jsx('div', { className: 'pt-1 text-[0.625rem] font-semibold', children: 'Events' }),
          ...[['mention', 'Mentions'], ['reply', 'Direct replies']].map(([value, label]) => jsxs('label', { className: 'flex items-center gap-2 text-[0.625rem]', children: [
            jsx('input', { type: 'checkbox', checked: selectedBuzzEvents.includes(value), onChange: () => toggleBuzzSelection(setSelectedBuzzEvents, value) }),
            label,
          ] }, value)),
        ] }),
        connector.id === 'notion' && jsx('button', { type: 'button', disabled: !token || discover.isPending, onClick: () => discover.mutate(), className: 'h-7 rounded-md border border-(--ui-stroke-secondary) px-2 text-[0.625rem] disabled:opacity-50', children: discover.isPending ? 'Loading…' : 'Load data sources' }),
        connector.id === 'notion' && dataSources.length > 0 && jsx('select', {
          value: dataSourceId,
          onChange: event => {
            const value = event.target.value
            setDataSourceId(value)
            setSchema(null)
            setMapping({ ...EMPTY_MAPPING, closed_values: [] })
            if (value) inspect.mutate(value)
          },
          className: 'h-8 w-full rounded-md border border-(--ui-stroke-secondary) bg-transparent px-2 text-[0.6875rem]',
          children: [
            jsx('option', { value: '', children: 'Select a task data source…' }, 'empty'),
            ...dataSources.map(item => jsx('option', { value: item.id, children: item.name }, item.id)),
          ],
        }),
        connector.id === 'notion' && dataSourceId && !schema && jsx('div', { className: 'flex items-center gap-2 text-[0.625rem] text-(--ui-text-quaternary)', children: inspect.isPending ? [jsx(GlyphSpinner, {}), 'Mapping standard fields…'] : 'Mapping failed. Select the source again to retry.' }),
        connector.id === 'notion' && schema && jsxs('div', { className: 'space-y-2 rounded-md border border-(--ui-stroke-secondary) p-2', children: [
          jsx('div', { className: 'text-[0.625rem] font-semibold', children: schema.display_name || 'Property Mapping' }),
          !schema.task_like && jsx('div', { className: 'rounded-md border border-(--ui-warning) p-2 text-[0.625rem] text-(--ui-warning)', children: 'This is not a task data source. Select one with Status and Assignee properties.' }),
          schema.task_like && !mapping.priority && jsx('div', { className: 'rounded-md border border-(--ui-warning) p-2 text-[0.625rem] text-(--ui-warning)', children: 'No Priority select property was detected. Add or select a Priority property.' }),
          schema.task_like && jsx('div', { className: 'grid grid-cols-2 gap-1 rounded-md bg-(--ui-bg-tertiary) p-2 text-[0.625rem] text-(--ui-text-tertiary)', children: [
            jsx('span', { children: `Title: ${mappingLabel(mapping.title)}` }),
            jsx('span', { children: `Status: ${mappingLabel(mapping.status)}` }),
            jsx('span', { children: `Assignee: ${mappingLabel(mapping.assignee)}` }),
            jsx('span', { children: `Priority: ${mappingLabel(mapping.priority)}` }),
            jsx('span', { children: `Due date: ${mappingLabel(mapping.due_at)}` }),
          ] }),
          ...(schema.task_like ? [
            ['title', 'Title', ['title'], false],
            ['status', 'Status', ['status', 'select'], false],
            ['assignee', 'Assignee', ['people'], true],
            ['priority', 'Priority', ['select'], true],
            ['due_at', 'Due date', ['date'], true],
          ].map(([key, label, types, optional]) => jsxs('label', { className: 'grid grid-cols-[5rem_1fr] items-center gap-2 text-[0.625rem]', children: [
            label,
            jsx('select', {
              value: mapping[key] || '',
              onChange: event => {
                const value = event.target.value
                if (key === 'status') {
                  const property = properties.find(item => item.name === value)
                  setMapping(current => ({ ...current, status: value, closed_values: property?.completed_options || [] }))
                } else {
                  setMapping(current => ({ ...current, [key]: value }))
                }
              },
              className: 'h-7 rounded-md border border-(--ui-stroke-secondary) bg-transparent px-1',
              children: propertyOptions(types, optional),
            }),
          ] }, key)) : []),
          schema.task_like && jsxs('label', { className: 'block text-[0.625rem]', children: [
            'Completed status values (comma-separated)',
            jsx('input', { value: (mapping.closed_values || []).join(', '), onChange: event => setMapping(current => ({ ...current, closed_values: event.target.value.split(',').map(item => item.trim()).filter(Boolean) })), className: 'mt-1 h-7 w-full rounded-md border border-(--ui-stroke-secondary) bg-transparent px-2' }),
          ] }),
        ] }),
        jsxs('div', { className: 'flex gap-2', children: [
          jsx('button', { type: 'button', disabled: !draftReady || connect.isPending, onClick: () => connect.mutate(baseBody), className: 'h-7 rounded-md bg-(--ui-accent) px-2 text-[0.625rem] font-semibold text-(--ui-bg-primary) disabled:opacity-50', children: connect.isPending ? 'Connecting…' : 'Connect' }),
          (connector.configured || onDone) && jsx('button', { type: 'button', disabled: connect.isPending, onClick: () => { setEditing(false); onDone?.() }, className: 'h-7 rounded-md border border-(--ui-stroke-secondary) px-2 text-[0.625rem]', children: 'Cancel' }),
        ] }),
      ] }),
      connector.configured && !editing && jsxs('div', { className: 'mt-3 space-y-2', children: [
        jsxs('div', { className: 'flex items-center justify-between rounded-lg border border-(--ui-stroke-secondary) px-2.5 py-2', children: [
          jsxs('div', { children: [
            jsx('div', { className: 'text-[0.6875rem] font-semibold', children: connector.disconnected ? 'Connection disconnected' : connector.enabled ? 'Connection active' : 'Connection inactive' }),
            jsx('div', { className: 'text-[0.5625rem] text-(--ui-text-quaternary)', children: connector.disconnected ? 'Switch ON to reconnect the detected Multica CLI account.' : connector.id === 'buzz' ? (connector.enabled ? 'Selected signals are included in Inbox.' : 'Selection is kept; Buzz polling is paused.') : connector.enabled ? 'Tasks are included in Mission Control.' : 'Credentials are kept; tasks are hidden.' }),
          ] }),
          jsxs('div', { className: 'flex items-center gap-2', children: [
            jsx('span', { className: 'text-[0.5625rem] font-bold', style: { color: connector.enabled ? 'var(--ui-accent)' : 'var(--ui-text-quaternary)' }, children: connector.enabled ? 'ON' : 'OFF' }),
            jsx('button', {
              type: 'button',
              role: 'switch',
              'aria-label': `${connector.display_name} connection`,
              'aria-checked': connector.enabled,
              disabled: toggleEnabled.isPending,
              onClick: () => toggleEnabled.mutate(!connector.enabled),
              className: 'relative h-5 w-9 rounded-full border transition-colors disabled:opacity-50',
              style: {
                borderColor: connector.enabled ? 'var(--ui-accent)' : 'var(--ui-stroke-secondary)',
                backgroundColor: connector.enabled
                  ? 'var(--ui-accent)'
                  : 'color-mix(in srgb, var(--ui-text-quaternary) 28%, transparent)',
              },
              children: jsx('span', {
                className: 'absolute top-0.5 size-4 rounded-full bg-white transition-transform',
                style: { left: '2px', transform: connector.enabled ? 'translateX(16px)' : 'translateX(0)' },
              }),
            }),
          ] }),
        ] }),
        jsxs('div', { className: 'flex gap-2', children: [
          connector.config_source !== 'cli' && jsx('button', { type: 'button', onClick: () => setEditing(true), className: 'h-7 rounded-md border border-(--ui-stroke-secondary) px-2 text-[0.625rem]', children: connector.id === 'buzz' ? 'Update selection' : 'Update access' }),
          !connector.disconnected && jsx('button', {
            type: 'button',
            disabled: removeConnection.isPending,
            onClick: () => {
              const detail = connector.id === 'buzz'
                ? 'The selected channels and events will be removed; Buzz CLI credentials stay untouched.'
                : connector.config_source === 'cli'
                ? 'External Multica CLI credentials will stay untouched.'
                : 'Saved credentials will be deleted.'
              if (window.confirm(`Remove ${connector.display_name} connection from Mission Control? ${detail}`)) removeConnection.mutate()
            },
            className: 'ml-auto h-7 rounded-md border border-(--ui-error) px-2 text-[0.625rem] text-(--ui-error)',
            children: removeConnection.isPending ? 'Removing…' : 'Remove connection',
          }),
        ] }),
      ] }),
    ],
  })
}

function ConnectorGroup({ source, connectors }) {
  const [adding, setAdding] = useState(false)
  const configured = connectors.filter(item => item.configured)
  const hasError = connectors.some(connector => connector.error)
  const [expanded, setExpanded] = useState(configured.length === 0 || hasError)
  const connectedCount = configured.filter(item => !item.disconnected).length
  const panelId = `connector-group-${source}`
  const template = connectors[0] || { id: source, display_name: SOURCE_LABELS[source] || source }
  const draft = {
    ...template,
    connection_id: null,
    connection_name: '',
    configured: false,
    enabled: false,
    healthy: false,
    error: null,
    account_summary: null,
    config_source: null,
    config_summary: null,
  }
  const showDraft = adding || configured.length === 0
  return jsxs('section', {
    className: 'rounded-xl border border-(--ui-stroke-secondary)',
    children: [
      jsxs('header', { className: 'flex items-center gap-1 p-2', children: [
        jsxs('button', {
          type: 'button',
          'aria-expanded': expanded,
          'aria-controls': panelId,
          onClick: () => setExpanded(current => !current),
          className: 'flex min-w-0 flex-1 items-center gap-2 rounded-md p-1 text-left hover:bg-(--chrome-action-hover)',
          children: [
            jsx(SourceMark, { source }),
            jsxs('div', { className: 'min-w-0 flex-1', children: [
              jsx('div', { className: 'truncate text-[0.75rem] font-semibold', children: SOURCE_LABELS[source] || source }),
              jsx('div', { className: `text-[0.5625rem] ${hasError ? 'text-(--ui-error)' : 'text-(--ui-text-quaternary)'}`, children: hasError ? 'Connection needs attention' : `${connectedCount} connected ${connectedCount === 1 ? 'account' : 'accounts'}` }),
            ] }),
            jsx(Codicon, { name: 'chevron-down', className: `shrink-0 transition-transform ${expanded ? 'rotate-180' : ''}`, 'aria-hidden': true }),
          ],
        }),
        jsx('button', {
          type: 'button',
          disabled: adding,
          title: `Add ${SOURCE_LABELS[source] || source} account`,
          'aria-label': `Add ${SOURCE_LABELS[source] || source} account`,
          onClick: () => { setAdding(true); setExpanded(true) },
          className: 'flex size-7 shrink-0 items-center justify-center rounded-md bg-(--ui-accent) text-(--ui-bg-primary) disabled:opacity-50',
          children: [
            jsx(Codicon, { name: 'add', 'aria-hidden': true }),
            jsx('span', { className: 'sr-only', children: 'Add account' }),
          ],
        }),
      ] }),
      expanded && jsx('div', { id: panelId, className: 'space-y-2 border-t border-(--ui-stroke-secondary) p-2', children: [
        ...configured.map(item => jsx(ConnectorCard, { connector: item }, item.connection_id)),
        showDraft && jsx(ConnectorCard, { connector: draft, onDone: () => setAdding(false) }, `${source}-draft`),
      ] }),
    ],
  })
}

function SetupPanel({ onClose }) {
  const connectorsQuery = useQuery({ queryKey: CONNECTORS_KEY, queryFn: () => ctx.rest('/connections') })
  const connectors = connectorsQuery.data?.connections || connectorsQuery.data || []
  return jsxs('div', {
    className: 'flex min-h-0 flex-1 flex-col',
    children: [
      jsxs('header', { className: 'flex items-center gap-2 border-b border-(--ui-stroke-secondary) px-2 py-2', children: [
        jsx('button', { type: 'button', onClick: onClose, className: 'flex size-7 items-center justify-center rounded-md hover:bg-(--chrome-action-hover)', children: jsx(Codicon, { name: 'arrow-left' }) }),
        jsx('strong', { className: 'text-[0.75rem]', children: 'Connector Setup' }),
      ] }),
      connectorsQuery.isLoading
        ? jsxs('div', { className: 'flex flex-1 items-center justify-center gap-2 text-[0.6875rem]', children: [jsx(GlyphSpinner, {}), 'Loading connectors…'] })
        : jsx('div', { className: 'min-h-0 flex-1 space-y-3 overflow-y-auto p-3', children: SETUP_SOURCES.map(source => jsx(ConnectorGroup, { source, connectors: connectors.filter(item => item.id === source) }, source)) }),
    ],
  })
}

function PrimaryTabs({ value, onChange, issueUnreadCount = 0, inboxUnreadCount = 0 }) {
  const tabs = [
    { id: 'issues', label: 'Issues', unreadCount: issueUnreadCount },
    { id: 'inbox', label: 'Inbox', unreadCount: inboxUnreadCount },
  ]
  return jsx('div', {
    role: 'tablist',
    'aria-label': 'Mission Control views',
    className: 'mt-2 grid grid-cols-2 gap-1 rounded-lg bg-(--ui-bg-tertiary) p-1',
    children: tabs.map(tab => jsxs('button', {
      type: 'button',
      role: 'tab',
      'aria-selected': value === tab.id,
      'aria-label': tab.unreadCount ? `${tab.label}, ${tab.unreadCount} unread` : tab.label,
      onClick: () => onChange(tab.id),
      className: `flex h-7 items-center justify-center gap-1.5 rounded-md text-[0.625rem] font-semibold ${value === tab.id ? 'bg-(--ui-bg-primary) text-(--ui-text-primary) shadow-sm' : 'text-(--ui-text-tertiary) hover:bg-(--chrome-action-hover)'}`,
      children: [
        tab.label,
        tab.unreadCount > 0 && jsx('span', { className: 'min-w-4 rounded-full bg-(--ui-accent) px-1 text-[0.5rem] leading-4 text-(--ui-bg-primary)', children: tab.unreadCount > 99 ? '99+' : tab.unreadCount }),
      ],
    }, tab.id)),
  })
}

function InboxRow({ item, capabilities, cleanupPending, onRead, onArchive, onSnooze, onAttach }) {
  return jsxs('article', {
    className: 'mx-2 mt-2 rounded-xl border border-(--ui-stroke-secondary) p-3',
    children: [
      jsxs('div', { className: 'flex items-center gap-2', children: [
        jsx(SourceMark, { source: item.source }),
        jsx('span', { className: 'text-[0.625rem] font-semibold text-(--ui-text-quaternary)', children: [item.kind, item.container?.name].filter(Boolean).join(' · ') }),
        item.unread && jsx('span', { className: 'ml-auto size-2 rounded-full bg-(--ui-accent)', title: 'Unread' }),
        jsx('span', { className: item.unread ? 'text-[0.5625rem] text-(--ui-text-quaternary)' : 'ml-auto text-[0.5625rem] text-(--ui-text-quaternary)', children: relativeTimestamp(item.created_at) }),
      ] }),
      jsx('div', { className: 'mt-2 text-[0.75rem] font-semibold', children: item.title }),
      item.preview && jsx('div', { className: 'mt-1 line-clamp-3 text-[0.625rem] leading-4 text-(--ui-text-quaternary)', children: item.preview }),
      jsxs('div', { className: 'mt-2 flex flex-wrap items-center gap-2', children: [
        item.actor && jsx(PersonAvatar, { person: item.actor }),
        jsx('span', { className: 'min-w-0 flex-1 truncate text-[0.625rem] text-(--ui-text-secondary)', children: item.actor?.name || 'Unknown actor' }),
        capabilities.read_scope !== 'none' && jsx('button', { type: 'button', disabled: cleanupPending, title: capabilities.read_scope === 'local' ? 'Read in Mission Control only' : `Mark read in ${SOURCE_LABELS[item.source]}`, 'aria-label': capabilities.read_scope === 'local' ? 'Read in Mission Control only' : `Mark read in ${SOURCE_LABELS[item.source]}`, onClick: () => onRead(item), className: 'flex h-6 items-center gap-1 rounded-md border border-(--ui-stroke-secondary) px-2 text-[0.5625rem] disabled:opacity-50', children: [capabilities.read_scope === 'local' ? jsx(HermesMark, {}) : jsx(SourceMark, { source: item.source, compact: true }), 'Read'] }),
        capabilities.snooze_scope !== 'none' && jsx('button', { type: 'button', disabled: cleanupPending, title: capabilities.snooze_scope === 'local' ? 'Snooze in Mission Control only' : `Snooze in ${SOURCE_LABELS[item.source]}`, 'aria-label': capabilities.snooze_scope === 'local' ? 'Snooze in Mission Control only' : `Snooze in ${SOURCE_LABELS[item.source]}`, onClick: () => onSnooze(item), className: 'flex h-6 items-center gap-1 rounded-md border border-(--ui-stroke-secondary) px-2 text-[0.5625rem] disabled:opacity-50', children: [jsx(Codicon, { name: 'clock' }), 'Snooze 1h'] }),
        capabilities.archive_scope !== 'none' && jsx('button', { type: 'button', disabled: cleanupPending, title: capabilities.archive_scope === 'local' ? 'Archive in Mission Control only' : `Archive in ${SOURCE_LABELS[item.source]}`, 'aria-label': capabilities.archive_scope === 'local' ? 'Archive in Mission Control only' : `Archive in ${SOURCE_LABELS[item.source]}`, onClick: () => onArchive(item), className: 'flex h-6 items-center gap-1 rounded-md border border-(--ui-stroke-secondary) px-2 text-[0.5625rem] disabled:opacity-50', children: [capabilities.archive_scope === 'local' ? jsx(HermesMark, {}) : jsx(SourceMark, { source: item.source, compact: true }), 'Archive'] }),
        capabilities.supports_context && item.context_capability === 'attach' && jsx('button', { type: 'button', disabled: cleanupPending, title: 'Attach to next prompt', onClick: () => onAttach(item), className: 'flex h-6 items-center gap-1 rounded-md border border-(--ui-stroke-secondary) px-2 text-[0.5625rem] disabled:opacity-50', children: [jsx(Codicon, { name: 'link' }), 'Attach'] }),

      ] }),
    ],
  })
}

function InboxPane({ activeTab, onTabChange, onSetup, inboxQuery, issueUnreadCount, inboxUnreadCount }) {
  const queryClient = useQueryClient()
  const [sourceFilter, setSourceFilter] = useState('all')
  const readMutation = useMutation({
    mutationFn: item => ctx.rest(`/inbox/${item.source}/${safePath(item.connection_id)}/${safePath(item.id)}/read`, { method: 'POST' }),
    onSuccess: (_result, item) => {
      queryClient.setQueryData(INBOX_KEY, current => current ? { ...current, items: (current.items || []).filter(candidate => !(candidate.source === item.source && candidate.connection_id === item.connection_id && candidate.id === item.id)) } : current)
      void queryClient.invalidateQueries({ queryKey: INBOX_KEY })
      haptic('success')
      host.notify({ kind: 'success', message: `Marked read in ${SOURCE_LABELS[item.source]}` })
    },
    onError: error => host.notify({ kind: 'error', message: errorMessage(error) }),
  })
  const archiveMutation = useMutation({
    mutationFn: item => ctx.rest(`/inbox/${item.source}/${safePath(item.connection_id)}/${safePath(item.id)}/archive`, { method: 'POST' }),
    onSuccess: async () => queryClient.invalidateQueries({ queryKey: INBOX_KEY }),
    onError: error => host.notify({ kind: 'error', message: errorMessage(error) }),
  })
  const snoozeMutation = useMutation({
    mutationFn: item => ctx.rest(`/inbox/${item.source}/${safePath(item.connection_id)}/${safePath(item.id)}/snooze`, { method: 'POST', body: { minutes: 60 } }),
    onSuccess: async () => queryClient.invalidateQueries({ queryKey: INBOX_KEY }),
    onError: error => host.notify({ kind: 'error', message: errorMessage(error) }),
  })
  const attachMutation = useMutation({
    mutationFn: item => ctx.rest(`/inbox/${item.source}/${safePath(item.connection_id)}/${safePath(item.id)}/context`),
    onSuccess: context => {
      linkedContext.set(context)
      haptic('success')
      host.notify({ kind: 'success', message: 'Inbox context will be attached to the next prompt' })
    },
    onError: error => host.notify({ kind: 'error', message: errorMessage(error) }),
  })
  const items = inboxQuery.data?.items || []
  const sourceFiltered = sourceFilter === 'all' ? items : items.filter(item => item.source === sourceFilter)
  const filtered = sourceFiltered
  const capabilityFor = item => inboxQuery.data?.capabilities?.[`${item.source}:${item.connection_id}`] || { supports_context: false, read_scope: 'none', archive_scope: 'none', snooze_scope: 'none' }
  const errors = inboxQuery.data?.errors || {}
  return jsxs('div', {
    className: 'flex h-full min-h-0 flex-col',
    children: [
      jsxs('header', { className: 'shrink-0 border-b border-(--ui-stroke-secondary) px-2 py-2', children: [
        jsxs('div', { className: 'flex items-center gap-2', children: [
          jsx(MissionControlIcon, {}),
          jsx('strong', { className: 'text-[0.75rem]', children: 'Mission Control' }),
          inboxQuery.isFetching && jsx(GlyphSpinner, {}),
          jsx(FilterMenu, {
            label: 'Filter inbox provider',
            value: sourceFilter,
            options: INBOX_SOURCES.map(source => ({ id: source, label: source === 'all' ? 'All providers' : SOURCE_LABELS[source], icon: source === 'all' ? jsx(Codicon, { name: 'inbox', 'aria-hidden': true }) : jsx(SourceMark, { source, compact: true }) })),
            onChange: value => { haptic('selection'); setSourceFilter(value) },
          }),
          jsx('button', { type: 'button', title: 'Refresh', onClick: () => inboxQuery.refetch(), className: 'flex size-7 items-center justify-center rounded-md hover:bg-(--chrome-action-hover)', children: jsx(Codicon, { name: 'refresh' }) }),
          jsx('button', { type: 'button', title: 'Connector Setup', onClick: onSetup, className: 'flex size-7 items-center justify-center rounded-md hover:bg-(--chrome-action-hover)', children: jsx(Codicon, { name: 'settings-gear' }) }),
        ] }),
        jsx(PrimaryTabs, { value: activeTab, onChange: onTabChange, issueUnreadCount, inboxUnreadCount }),
      ] }),
      jsx(ProviderErrors, { errors }),
      inboxQuery.isLoading && jsxs('div', { className: 'flex flex-1 items-center justify-center gap-2 text-[0.6875rem] text-(--ui-text-quaternary)', children: [jsx(GlyphSpinner, {}), 'Loading inbox…'] }),
      inboxQuery.error && !inboxQuery.data && jsx('div', { className: 'm-3 rounded-md border border-(--ui-error) p-2 text-[0.6875rem]', children: errorMessage(inboxQuery.error) }),
      !inboxQuery.isLoading && !inboxQuery.error && filtered.length === 0 && jsxs('div', { className: 'flex flex-1 flex-col items-center justify-center gap-1 px-4 text-center', children: [
        jsx(Codicon, { name: 'mail-read', className: 'text-(--ui-accent)' }),
        jsx('div', { className: 'text-[0.75rem] font-medium', children: 'Inbox is empty' }),
        jsx('div', { className: 'text-[0.625rem] text-(--ui-text-quaternary)', children: 'All caught up.' }),
      ] }),
      filtered.length > 0 && jsx('div', { className: 'min-h-0 flex-1 overflow-y-auto pb-2', children: filtered.map(item => jsx(InboxRow, {
        item,
        capabilities: capabilityFor(item),
        cleanupPending: readMutation.isPending || archiveMutation.isPending || snoozeMutation.isPending || attachMutation.isPending,
        onRead: selectedItem => readMutation.mutate(selectedItem),
        onArchive: selectedItem => archiveMutation.mutate(selectedItem),
        onSnooze: selectedItem => snoozeMutation.mutate(selectedItem),
        onAttach: selectedItem => attachMutation.mutate(selectedItem),
      }, `${item.source}:${item.connection_id || ''}:${item.id}`)) }),
    ],
  })
}

function MissionControlPane() {
  const queryClient = useQueryClient()
  const [activeTab, setActiveTab] = useState('issues')
  const [filter, setFilter] = useState('all')
  const [selected, setSelected] = useState(null)
  const [setup, setSetup] = useState(false)
  const [pendingId, setPendingId] = useState(null)
  const [issueReadState, setIssueReadState] = useState(() => {
    const stored = ctx.storage.get(ISSUE_READ_VERSIONS_KEY, { seeded: false, versions: {} })
    return stored && typeof stored === 'object' && typeof stored.versions === 'object'
      ? stored
      : { seeded: false, versions: {} }
  })
  const tasksQuery = useQuery({ queryKey: TASKS_KEY, queryFn: () => ctx.rest('/tasks'), refetchInterval: POLL_MS })
  const inboxQuery = useQuery({ queryKey: INBOX_KEY, queryFn: () => ctx.rest('/inbox'), refetchInterval: POLL_MS })
  const tasks = tasksQuery.data?.tasks || []
  const inboxItems = inboxQuery.data?.items || []

  useEffect(() => {
    if (!tasksQuery.data) return
    setIssueReadState(current => {
      if (!current.seeded) {
        const seeded = seedIssueReadVersions(tasks)
        ctx.storage.set(ISSUE_READ_VERSIONS_KEY, seeded)
        return seeded
      }
      const activeKeys = new Set(tasks.map(issueReadKey))
      const versions = Object.fromEntries(Object.entries(current.versions || {}).filter(([key]) => activeKeys.has(key)))
      if (Object.keys(versions).length === Object.keys(current.versions || {}).length) return current
      const pruned = { seeded: true, versions }
      ctx.storage.set(ISSUE_READ_VERSIONS_KEY, pruned)
      return pruned
    })
  }, [tasksQuery.data])

  const acknowledgeIssue = task => {
    setIssueReadState(current => {
      const next = { seeded: true, versions: { ...(current.versions || {}), [issueReadKey(task)]: task.updated_at } }
      ctx.storage.set(ISSUE_READ_VERSIONS_KEY, next)
      return next
    })
  }
  const issueUnreadCount = tasks.filter(task => issueIsUnread(task, issueReadState)).length
  const inboxUnreadCount = inboxItems.length
  const statusMutation = useMutation({
    mutationFn: ({ task, statusId }) => ctx.rest(`/tasks/${task.source}/${safePath(task.connection_id)}/${safePath(task.id)}/status`, { method: 'POST', body: { status_id: statusId } }),
    onMutate: ({ task }) => setPendingId(`${task.source}:${task.connection_id}:${task.id}`),
    onSuccess: async (result, { task, statusId }) => {
      const option = task.status_options?.find(item => item.id === statusId)
      setSelected(current => current?.id === task.id && current?.source === task.source && current?.connection_id === task.connection_id ? { ...current, status: option || current.status } : current)
      acknowledgeIssue(result || task)
      haptic('success')
      await queryClient.invalidateQueries({ queryKey: TASKS_KEY })
    },
    onError: error => host.notify({ kind: 'error', message: errorMessage(error) }),
    onSettled: () => setPendingId(null),
  })
  const contextQuery = useQuery({
    queryKey: [ID, 'context', selected?.source, selected?.connection_id, selected?.id],
    queryFn: () => ctx.rest(`/tasks/${selected.source}/${safePath(selected.connection_id)}/${safePath(selected.id)}/context`),
    enabled: Boolean(selected),
  })

  if (setup) return jsx(SetupPanel, { onClose: () => setSetup(false) })
  if (activeTab === 'inbox') return jsx(InboxPane, {
    activeTab,
    onTabChange: value => { haptic('selection'); setActiveTab(value) },
    onSetup: () => setSetup(true),
    inboxQuery,
    issueUnreadCount,
    inboxUnreadCount,
  })
  if (selected) return jsx(TaskDetail, {
    task: selected,
    contextQuery,
    unread: issueIsUnread(selected, issueReadState),
    statusPending: statusMutation.isPending && pendingId === `${selected.source}:${selected.connection_id}:${selected.id}`,
    onBack: () => setSelected(null),
    onLink: () => {
      if (!contextQuery.data) return
      linkedContext.set(contextQuery.data)
      haptic('success')
      host.notify({ kind: 'success', message: `${selected.key || selected.id} will be attached to the next prompt` })
    },
    onStatus: (task, statusId) => statusMutation.mutate({ task, statusId }),
    onRead: acknowledgeIssue,
  })

  const filtered = filter === 'all' ? tasks : tasks.filter(task => task.source === filter)
  const errors = tasksQuery.data?.errors || {}
  return jsxs('div', {
    className: 'flex h-full min-h-0 flex-col',
    children: [
      jsxs('header', { className: 'shrink-0 border-b border-(--ui-stroke-secondary) px-2 py-2', children: [
        jsxs('div', { className: 'flex items-center gap-2', children: [
          jsx(MissionControlIcon, {}),
          jsx('strong', { className: 'text-[0.75rem]', children: 'Mission Control' }),
          tasksQuery.isFetching && jsx(GlyphSpinner, {}),
          jsx(ProviderFilterMenu, { value: filter, onChange: value => { haptic('selection'); setFilter(value) } }),
          jsx('button', { type: 'button', title: 'Refresh', onClick: () => tasksQuery.refetch(), className: 'flex size-7 items-center justify-center rounded-md hover:bg-(--chrome-action-hover)', children: jsx(Codicon, { name: 'refresh' }) }),
          jsx('button', { type: 'button', title: 'Connector Setup', onClick: () => setSetup(true), className: 'flex size-7 items-center justify-center rounded-md hover:bg-(--chrome-action-hover)', children: jsx(Codicon, { name: 'settings-gear' }) }),
        ] }),
        jsx(PrimaryTabs, { value: activeTab, onChange: value => { haptic('selection'); setActiveTab(value) }, issueUnreadCount, inboxUnreadCount }),
      ] }),
      jsx(ProviderErrors, { errors }),
      tasksQuery.isLoading && jsxs('div', { className: 'flex flex-1 items-center justify-center gap-2 text-[0.6875rem] text-(--ui-text-quaternary)', children: [jsx(GlyphSpinner, {}), 'Loading tasks…'] }),
      tasksQuery.error && jsx('div', { className: 'm-3 rounded-md border border-(--ui-error) p-2 text-[0.6875rem]', children: errorMessage(tasksQuery.error) }),
      !tasksQuery.isLoading && !tasksQuery.error && filtered.length === 0 && jsxs('div', { className: 'flex flex-1 flex-col items-center justify-center gap-1 px-4 text-center', children: [jsx(Codicon, { name: 'check-all', className: 'text-(--ui-accent)' }), jsx('div', { className: 'text-[0.75rem] font-medium', children: 'No open tasks' }), jsx('div', { className: 'text-[0.625rem] text-(--ui-text-quaternary)', children: filter === 'all' ? 'All connected sources are empty.' : `${SOURCE_LABELS[filter]} is empty.` })] }),
      filtered.length > 0 && jsx('div', { className: 'min-h-0 flex-1 overflow-y-auto pb-2', children: filtered.map(task => jsx(TaskRow, {
        task,
        selected: false,
        unread: issueIsUnread(task, issueReadState),
        statusPending: statusMutation.isPending && pendingId === `${task.source}:${task.connection_id}:${task.id}`,
        onSelect: setSelected,
        onStatus: (selectedTask, statusId) => statusMutation.mutate({ task: selectedTask, statusId }),
        onRead: acknowledgeIssue,
      }, `${task.source}:${task.connection_id}:${task.id}`)) }),
    ],
  })
}

export default {
  id: ID,
  name: 'Mission Control',
  register(pluginCtx) {
    ctx = { ...pluginCtx, rest: primaryMissionRest }
    pluginCtx.register({
      id: 'right-pane',
      area: 'panes',
      title: 'Mission Control',
      data: { placement: 'right', dock: { pane: 'workspace', pos: 'right' }, width: '360px' },
      render: () => jsx(MissionControlPane, {}),
    })
    pluginCtx.register({ id: 'linked-task-banner', area: COMPOSER_AREAS.top, order: 20, render: () => jsx(LinkedTaskBanner, {}) })
    pluginCtx.register({
      id: 'linked-task-middleware',
      area: COMPOSER_AREAS.middleware,
      order: 20,
      data: {
        handler: draft => {
          const context = linkedContext.get()
          if (!context?.task) return draft
          const contextText = serializeTaskContext(context)
          const userText = draft.text.trim()
          linkedContext.set(null)
          return { ...draft, text: userText ? `${userText}\n\n${contextText}` : contextText }
        },
      },
    })
  },
}
