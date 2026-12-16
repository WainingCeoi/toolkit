import { useEffect, useMemo, useState } from 'react'
import { counted, useI18n, type Translate } from '../i18n'
import { api } from '../api'
import { useToolJob } from '../jobs'
import { useToolActivity, useToolBusy } from '../toolHost'
import { remuxProgress } from '../tasks'
import Button from '../components/Button'
import FolderField from '../components/FolderField'
import Icon from '../components/Icon'
import JobPanel from '../components/JobPanel'
import ProgressPanel, { Elapsed, Meter } from '../components/ProgressPanel'
import RemuxStrip from '../components/RemuxStrip'
import ToolHeader from '../components/ToolHeader'
import ToolIcon from '../components/ToolIcon'
import type { Job, RemuxResult, RemuxStartPayload, RemuxVideo, SubtitleMatch } from '../types/api'
import './remux.css'

const baseName = (path: string) => path.split('/').pop()
type Run = { id: string; source: string; payload: RemuxStartPayload }

function failureReason(error: string, t: Translate) {
  if (/matches no streams|stream map .* matches no/i.test(error)) {
    return t('找不到所选轨道，请检查音轨、字幕和轨道编号。', 'A selected track is missing. Check the audio, subtitle, and track numbers.')
  }
  if (/permission denied/i.test(error)) return t('没有访问权限，请检查输入文件和输出目录的权限。', 'Access denied. Check permissions for the input files and output folder.')
  if (/no space left on device/i.test(error)) return t('磁盘空间不足，请释放空间或更换输出目录。', 'The disk is full. Free up space or choose another output folder.')
  if (/invalid data found when processing input|header parsing failed/i.test(error)) {
    return t('无法读取输入文件，请检查文件是否完整、格式是否正确。', 'Cannot read the input file. Check that it is complete and in a supported format.')
  }
  if (/no such file or directory/i.test(error)) return t('找不到文件或目录，请重新扫描。', 'A file or folder is missing. Scan again.')
  return t('封装失败，请查看 FFmpeg 日志。', 'Remux failed. Check the FFmpeg log.')
}

function trackSummary(payload: RemuxStartPayload, t: Translate) {
  const { include_video, video_index, audio_value, include_subtitle, subtitle_index, use_external_sub } = payload
  return [
    include_video ? t('视频轨 ', 'Video track ') + video_index : t('不保留视频', 'No video'),
    audio_value ? t(`音轨 ${audio_value}`, `Audio ${audio_value.includes(',') ? 'tracks' : 'track'} ${audio_value}`) : t('不保留音频', 'No audio'),
    include_subtitle ? t('内嵌字幕轨 ', 'Embedded subtitle track ') + subtitle_index : t('不保留内嵌字幕', 'No embedded subtitles'),
    use_external_sub && t('优先外挂字幕', 'Prefer external subtitles'),
  ].filter(Boolean).join(' · ')
}

function Batch({ job, run, onNew }: {
  job: Job<RemuxResult>
  run: Run | null
  onNew: (path?: string) => void
}) {
  const { t } = useI18n()
  const filters = {
    all: t('全部', 'All'), running: t('封装中', 'Remuxing'), pending: t('排队', 'Queued'),
    done: t('成功', 'Succeeded'), failed: t('失败', 'Failed'), stopped: t('未完成', 'Unfinished'),
  }
  type Filter = keyof typeof filters
  const [filter, setFilter] = useState<Filter>('all')
  const [expanded, setExpanded] = useState<number | null>(null)
  const [settings, setSettings] = useState(false)
  const { rows, counts, title, status } = remuxProgress(job, t)
  const live = job.state === 'running'
  const out = job.result?.out_folder ?? run?.payload.out_folder
  const workers = run?.payload.max_workers
  const interrupted = counts.running
    ? t(`将中断正在封装的 ${counts.running} 个文件。`, `This interrupts ${counted(counts.running, 'file')} in progress. `) : ''
  const queued = counts.pending
    ? t(`${counts.pending} 个排队文件不会开始。`, `${counted(counts.pending, 'queued file')} will not start. `) : ''
  const selected = !live && (filter === 'pending' || filter === 'running') ? 'all' : filter
  const list = rows.map((row, i) => ({ ...row, i })).filter(row => selected === 'all' || row.status === selected)

  return (
    <JobPanel
      snapshot={job}
      title={title}
      status={status}
      segments={<RemuxStrip items={job.items} />}
      stopHint={interrupted + queued + t('已成功的输出文件会保留。', 'Completed files will be kept.')}
      actions={!live && <Button size="sm" onClick={() => onNew()}><Icon name="plus" size={15} />{t('新建任务', 'New task')}</Button>}
      detail={out && <>
        <div className="row space-between">
          <span className="rx-output"><Icon name="folder" size={16} /> {t('输出到', 'Output')} <strong>{out}</strong></span>
          {run && <button type="button" className="quiet-link" aria-expanded={settings} onClick={() => setSettings(!settings)}>
            {t('任务设置', 'Task settings')} <Icon name="chevron" size={14} />
          </button>}
        </div>
        {settings && run && <div className="rx-settings">
          {t('源目录', 'Source folder')} · {run.source}<br />
          {workers && <div>{t(`同时处理 · ${workers} 个文件`, `Files in parallel · ${workers}`)}</div>}
          {t('轨道设置', 'Tracks')} · {trackSummary(run.payload, t)}
        </div>}
      </>}
    >
      {rows.length > 0 && <div className="status-tabs" role="group" aria-label={t('按文件状态筛选', 'Filter by file status')}>
        {(Object.keys(filters) as Filter[]).map(key => {
          if (key === 'stopped' ? !counts.stopped : !live && (key === 'pending' || key === 'running')) return null
          const count = key === 'all' ? rows.length : counts[key]
          return (
            <button type="button" key={key} aria-pressed={selected === key} onClick={() => setFilter(key)}>
              {filters[key]}<small className={key === 'failed' && count ? 'status-failed' : ''}>{count}</small>
            </button>
          )
        })}
      </div>}
      {rows.length > 0 && !list.length && <p className="hint">{t('当前没有这类文件。', 'No files match this filter.')}</p>}
      {list.map(({ name, i, pct, error, status: state, started_at, finished_at }) => {
        const active = state === 'running'
        const open = expanded === i
        const source = run?.payload.selected[i]
        const current = state === 'stopped' ? (started_at ? t('已中断', 'Interrupted') : t('未开始', 'Not started'))
          : state === 'pending' ? t('排队中', 'Queued') : active && job.cancelling ? t('正在停止', 'Stopping') : filters[state]
        return (
          <div className="rx-entry" key={i}>
            <button type="button" className="rx-line" aria-expanded={open} onClick={() => setExpanded(open ? null : i)}>
              <span className="rx-file"><ToolIcon slug="remux" size={32} />{name}</span>
              {active ? <span className="rx-percent"><Meter current={pct} total={100} label={name + t(' 封装进度', ' remux progress')} />{pct}%</span>
                : <span className="rx-hint">
                  {error ? t('查看失败原因', 'View error') : started_at && finished_at && <Elapsed start={started_at} end={finished_at} />}
                </span>}
              <span className={'rx-state status-' + state}>
                {active ? <i /> : <Icon name={state === 'done' ? 'success' : state === 'failed' ? 'error' : state === 'pending' ? 'clock' : 'stopped'} size={15} />}
                {current}
              </span>
              <Icon name="chevron" size={15} />
            </button>
            {open && <div className="rx-info">
              {error && <>
                <p className="status-failed">{failureReason(error, t)}</p>
                <details><summary>{t('FFmpeg 日志', 'FFmpeg log')}</summary><div className="rx-error">{error}</div></details>
              </>}
              <p>{t('源文件', 'Source file')} · {source ?? name}</p>
              {out && state !== 'failed' && <p>
                {state === 'done' ? t('已输出', 'Saved to') : t('目标文件', 'Destination')} · {out.replace(/\/$/, '')}/{name}
              </p>}
              {source && run?.payload.external_sub_map?.[source] && <p>{t('外挂字幕', 'External subtitles')} · {run.payload.external_sub_map[source]}</p>}
              {state === 'pending' && <p>{job.cancelling
                ? t('已请求停止，本文件不会开始。', 'Stop requested. This file will not start.')
                : t(`已有 ${counts.running} 个文件在处理，有空位后会自动开始。`,
                  `${counted(counts.running, 'file')} in progress. This file starts when a slot opens.`)}</p>}
              {state === 'stopped' && started_at && <p>{t(`停止时已处理到 ${pct}%，本文件未完成。`, `Stopped at ${pct}%. This file is incomplete.`)}</p>}
              {active && run && <p>{t('轨道设置', 'Tracks')} · {trackSummary(run.payload, t)}</p>}
              {active && started_at && <Elapsed start={started_at} />}
              {!live && source && state !== 'done' &&
                <Button size="sm" onClick={() => onNew(source)}>{t('用此文件新建任务', 'Start a new task with this file')}</Button>}
            </div>}
          </div>
        )
      })}
    </JobPanel>
  )
}

function TrackIndex({ label, value, change }: { label: string; value: string; change: (s: string) => void }) {
  return <label className="rx-field">{label}
    <input type="number" className="control" min="0" step="1" value={value} onChange={e => change(e.target.value)} />
  </label>
}

export default function Remux() {
  const { t, errorText } = useI18n()
  const [folder, setFolder] = useState('')
  const [videos, setVideos] = useState<RemuxVideo[]>([])
  const [selected, setSelected] = useState<string[]>([])
  const [scanned, setScanned] = useState(false)
  const [scanning, setScanning] = useState(false)
  const [includeVideo, setIncludeVideo] = useState(true)
  const [videoIdx, setVideoIdx] = useState('0')
  const [audio, setAudio] = useState<'single' | 'multiple' | 'none'>('single')
  const [audioIdx, setAudioIdx] = useState('0')
  const [audioMulti, setAudioMulti] = useState('0,1')
  const [includeSubtitle, setIncludeSubtitle] = useState(true)
  const [subIdx, setSubIdx] = useState('0')
  const [subLang, setSubLang] = useState('chi')
  const [useExternalSub, setUseExternalSub] = useState(false)
  const [subFolder, setSubFolder] = useState('')
  const [lookup, setLookup] = useState<{ key: string; matches: SubtitleMatch[]; error?: string } | null>(null)
  const [outFolder, setOutFolder] = useState('~/Desktop/🎬')
  const [workers, setWorkers] = useState(4)
  const [ffmpegReady, setFfmpegReady] = useState<boolean | null>(null)
  const [run, setRun] = useState<Run | null>(null)
  const { start, snapshot, running, error, setError, newTask } = useToolJob<RemuxResult>('/tools/remux')
  const selectedSet = useMemo(() => new Set(selected), [selected])
  const selectedPaths = useMemo(
    () => videos.filter(v => selectedSet.has(v.path)).map(v => v.path),
    [videos, selectedSet],
  )

  useToolBusy(scanning)
  useToolActivity(scanning ? 'running' : null, t('正在扫描视频', 'Scanning for videos'), folder)
  useEffect(() => {
    let alive = true
    api.health().then(health => { if (alive) setFfmpegReady(health.ffmpeg) }).catch(() => {})
    return () => { alive = false }
  }, [])

  const key = !running && !snapshot && useExternalSub && selectedPaths.length
    ? JSON.stringify([(subFolder || folder).trim(), selectedPaths]) : null
  const matching = key && lookup?.key !== key
  const matches = key && lookup?.key === key ? lookup.matches : []
  const matchError = key && lookup?.key === key ? lookup.error : null

  useEffect(() => {
    if (!key) return
    const [dir, paths] = JSON.parse(key) as [string, string[]]
    let stale = false
    const timer = setTimeout(async () => {
      try {
        const { matches } = await api.remuxSubtitles(dir, paths)
        if (!stale) setLookup({ key, matches })
      } catch (err) {
        if (!stale) setLookup({ key, matches: [], error: (err as Error).message })
      }
    }, 300)
    return () => { stale = true; clearTimeout(timer) }
  }, [key])

  async function scan() {
    setScanning(true)
    setError(null)
    setLookup(null)
    try {
      const { videos: found } = await api.remuxScan(folder.trim())
      setVideos(found)
      setScanned(true)
      setSelected(found.filter(file => !scanned || selectedSet.has(file.path)).map(file => file.path))
    } catch (err) {
      setVideos([])
      setSelected([])
      setScanned(false)
      setError((err as Error).message)
    } finally {
      setScanning(false)
    }
  }

  const audioValue = audio === 'single' ? audioIdx : audio === 'multiple' ? audioMulti.trim() : ''
  const validTracks = (!includeVideo || /^\d+$/.test(videoIdx))
    && (!includeSubtitle || /^\d+$/.test(subIdx))
    && (audio === 'none' || (audio === 'single' ? /^\d+$/.test(audioValue) : /^\d+(\s*,\s*\d+)*$/.test(audioValue)))
  const noTracks = !includeVideo && !includeSubtitle && !audioValue
    && (!useExternalSub || matches.length !== selectedPaths.length || matches.some(m => !m.subtitle))
  const canStart = !running && !scanning && selectedPaths.length > 0 && !!outFolder.trim()
    && ffmpegReady !== false && !matching && !matchError && validTracks && !noTracks

  async function startRemux() {
    if (!canStart) return
    const payload: RemuxStartPayload = {
      selected: selectedPaths,
      include_video: includeVideo, video_index: includeVideo ? Number(videoIdx) : 0,
      multi_audio: audio !== 'single', audio_value: audioValue,
      include_subtitle: includeSubtitle, subtitle_index: includeSubtitle ? Number(subIdx) : 0,
      sub_lang: subLang, use_external_sub: useExternalSub,
      external_sub_map: Object.fromEntries(matches.map(m => [m.video, m.subtitle])),
      out_folder: outFolder.trim(), max_workers: workers,
    }
    const id = await start(() => api.remuxStart(payload))
    if (id) setRun({ id, source: folder, payload })
  }

  function reset(path?: string) {
    if (path) setSelected([path])
    setLookup(null)
    newTask()
  }

  return (
    <div>
      <ToolHeader slug="remux" />
      {error && <div className="note error" role="alert">{errorText(error)}</div>}
      {snapshot ? <Batch key={snapshot.id} job={snapshot} run={run?.id === snapshot.id ? run : null} onNew={reset} />
        : running ? <ProgressPanel status="running" title={t('正在提交封装任务', 'Submitting remux task')} /> : (
          <div className="rx-form">
            <div className="rx-source">
              <fieldset disabled={scanning}>
                <FolderField label={t('源目录', 'Source folder')} value={folder} onChange={path => {
                  setFolder(path)
                  setScanned(false)
                  setSelected([])
                  setVideos([])
                  setError(null)
                }} placeholder={t('选择包含视频的文件夹', 'Choose a folder containing videos')} startDir="~/Desktop" />
              </fieldset>
              <Button onClick={scan} disabled={scanning || !folder.trim()} loading={scanning}>
                <Icon name="search" size={15} />{scanned ? t('重新扫描', 'Scan again') : t('扫描视频', 'Scan videos')}
              </Button>
            </div>
            {scanning && <ProgressPanel status="running" title={t('正在扫描视频', 'Scanning for videos')} />}
            {scanned && !videos.length && <p className="hint">{t('目录中未找到可封装的视频。', 'No supported videos found in this folder.')}</p>}
            <div className="rx-output-row">
              <FolderField label={t('输出目录', 'Output folder')} value={outFolder} onChange={setOutFolder} startDir="~/Desktop" />
              <label className="rx-field">{t('同时处理', 'Files in parallel')}
                <select value={workers} className="control" onChange={e => setWorkers(Number(e.target.value))}>
                  {Array.from({ length: 8 }, (_, i) => <option key={i} value={i+1}>{t(`${i + 1} 个文件`, counted(i + 1, 'file'))}</option>)}
                </select>
              </label>
            </div>
            <details className="rx-tracks">
              <summary>{t('轨道与字幕', 'Tracks and subtitles')}<span>{t('轨道编号从 0 开始', 'Track numbers start at 0')}</span></summary>
              <div className="rx-options">
                <div>
                  <label className="check">
                    <input type="checkbox" checked={includeVideo} onChange={e => setIncludeVideo(e.target.checked)} />
                    {t('保留视频', 'Keep video')}
                  </label>
                  {includeVideo && <TrackIndex label={t('视频轨编号', 'Video track number')} value={videoIdx} change={setVideoIdx} />}
                </div>
                <div>
                  <label className="rx-field">{t('音频', 'Audio')}
                    <select className="control" value={audio} onChange={e => setAudio(e.target.value as typeof audio)}>
                      <option value="single">{t('单条音轨', 'Single track')}</option>
                      <option value="multiple">{t('多条音轨', 'Multiple tracks')}</option>
                      <option value="none">{t('不保留音频', 'No audio')}</option>
                    </select>
                  </label>
                  {audio === 'single' && <TrackIndex label={t('音轨编号', 'Audio track number')} value={audioIdx} change={setAudioIdx} />}
                  {audio === 'multiple' && <label className="rx-field">{t('音轨编号，用逗号分隔', 'Tracks, comma-separated')}
                    <input className="control" value={audioMulti} onChange={e => setAudioMulti(e.target.value)} placeholder="0,1" />
                  </label>}
                </div>
                <div>
                  <label className="check">
                    <input type="checkbox" checked={includeSubtitle} onChange={e => setIncludeSubtitle(e.target.checked)} />
                    {t('保留内嵌字幕', 'Keep embedded subtitles')}
                  </label>
                  {includeSubtitle && <TrackIndex label={t('字幕轨编号', 'Subtitle track number')} value={subIdx} change={setSubIdx} />}
                  {(includeSubtitle || useExternalSub) && <label className="rx-field">{t('字幕语言标记', 'Subtitle language code')}
                    <input className="control" value={subLang} onChange={e => setSubLang(e.target.value)} />
                  </label>}
                </div>
              </div>
              <label className="check">
                <input type="checkbox" checked={useExternalSub} onChange={e => setUseExternalSub(e.target.checked)} />
                {t('优先使用同名外挂字幕', 'Prefer external subtitles with matching filenames')}
              </label>
              {useExternalSub && <>
                <FolderField
                  label={t('字幕目录', 'Subtitle folder')} value={subFolder} onChange={setSubFolder}
                  placeholder={t('留空使用源目录', 'Leave blank to use the source folder')} startDir={folder || '~/Desktop'}
                />
                {matchError && <div className="note error">{errorText(matchError)}</div>}
                {matches.length > 0 && <table className="table">
                  <thead><tr><th>{t('视频', 'Video')}</th><th>{t('外挂字幕', 'External subtitles')}</th></tr></thead>
                  <tbody>{matches.map(m => (
                    <tr key={m.video}>
                      <td>{baseName(m.video)}</td>
                      <td>{m.subtitle ? baseName(m.subtitle) : t('未匹配', 'No match')}</td>
                    </tr>
                  ))}</tbody>
                </table>}
              </>}
            </details>
            {videos.length > 0 && !scanning && <section>
              <div className="row space-between">
                <h2>{t('选择文件', 'Choose files')} <small>
                  {t(`已选 ${selectedPaths.length} / ${videos.length}`, `${selectedPaths.length} / ${videos.length} selected`)}
                </small></h2>
                <Button size="sm" variant="ghost" onClick={() => setSelected(selectedPaths.length === videos.length ? [] : videos.map(v => v.path))}>
                  {selectedPaths.length === videos.length ? t('取消全选', 'Deselect all') : t('全选', 'Select all')}
                </Button>
              </div>
              <div className="rx-choices">
                {videos.map(v => <label className="check" key={v.path}>
                  <input type="checkbox" checked={selectedSet.has(v.path)}
                    onChange={e => setSelected(e.target.checked ? [...selected, v.path] : selected.filter(p => p !== v.path))}
                  />
                  <ToolIcon slug="remux" size={28} />{v.name}
                </label>)}
              </div>
            </section>}
            {ffmpegReady === false && <div className="note warn">
              {t('未找到 FFmpeg，请安装', 'FFmpeg is missing. Run')} <code>brew install ffmpeg</code> {t('后重新加载。', 'and reload.')}
            </div>}
            {!validTracks && <div role="alert" className="note warn">
              {t('轨道编号需要填写非负整数，多条音轨用逗号分隔。', 'Enter whole numbers starting at 0. Separate audio track numbers with commas.')}
            </div>}
            {noTracks && !matching && <div role="alert" className="note warn">{t('每个视频至少需要保留一条轨道。', 'Keep at least one track for each video.')}</div>}
            <div className="row">
              <Button variant="primary" disabled={!canStart} onClick={startRemux}>
                {matching ? t('正在匹配字幕…', 'Matching subtitles…') : selectedPaths.length
                  ? t(`开始封装 ${selectedPaths.length} 个文件`, `Remux ${counted(selectedPaths.length, 'file')}`)
                  : t('开始封装', 'Start remuxing')}
              </Button>
              <span className="hint">
                {t('无损封装，保留原文件名和扩展名。输出目录中的同名文件会被覆盖。',
                  'Remuxing preserves quality, filenames, and extensions. It overwrites files with matching names in the output folder.')}
              </span>
            </div>
          </div>
        )}
    </div>
  )
}
