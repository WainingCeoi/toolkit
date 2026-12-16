import { useEffect, useMemo, useState } from 'react'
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
const filters = {
  all: '全部', running: '封装中', pending: '排队', done: '成功', failed: '失败', stopped: '未完成',
}
type Filter = keyof typeof filters

function failureReason(error: string) {
  if (/matches no streams|stream map .* matches no/i.test(error)) {
    return '找不到所选轨道，请检查音轨、字幕和轨道编号。'
  }
  if (/permission denied/i.test(error)) return '没有访问权限，请检查输入文件和输出目录的权限。'
  if (/no space left on device/i.test(error)) return '磁盘空间不足，请释放空间或更换输出目录。'
  if (/invalid data found when processing input|header parsing failed/i.test(error)) {
    return '无法读取输入文件，请检查文件是否完整、格式是否正确。'
  }
  if (/no such file or directory/i.test(error)) return '找不到文件或目录，请重新扫描。'
  return '封装失败，请查看 FFmpeg 日志。'
}

function trackSummary(payload: RemuxStartPayload) {
  const { include_video, video_index, audio_value, include_subtitle, subtitle_index, use_external_sub } = payload
  return [
    include_video ? '视频轨 ' + video_index : '不保留视频',
    audio_value ? '音轨 ' + audio_value : '不保留音频',
    include_subtitle ? '内嵌字幕轨 ' + subtitle_index : '不保留内嵌字幕',
    use_external_sub && '优先外挂字幕',
  ].filter(Boolean).join(' · ')
}

function Batch({ job, run, onNew }: {
  job: Job<RemuxResult>
  run: Run | null
  onNew: (path?: string) => void
}) {
  const [filter, setFilter] = useState<Filter>('all')
  const [expanded, setExpanded] = useState<number | null>(null)
  const [settings, setSettings] = useState(false)
  const { rows, counts, title, status } = remuxProgress(job)
  const live = job.state === 'running'
  const out = job.result?.out_folder ?? run?.payload.out_folder
  const interrupted = counts.running ? `将中断正在封装的 ${counts.running} 个文件。` : ''
  const queued = counts.pending ? `${counts.pending} 个排队文件不会开始。` : ''
  const selected = !live && (filter === 'pending' || filter === 'running') ? 'all' : filter
  const list = rows.map((row, i) => ({ ...row, i })).filter(row => selected === 'all' || row.status === selected)

  return (
    <JobPanel
      snapshot={job}
      title={title}
      status={status}
      segments={<RemuxStrip items={job.items} />}
      stopHint={interrupted + queued + '已成功的输出文件会保留。'}
      actions={!live && <Button size="sm" onClick={() => onNew()}><Icon name="plus" size={15} />新建任务</Button>}
      detail={out && <>
        <div className="row space-between">
          <span className="rx-output"><Icon name="folder" size={16} /> 输出到 <strong>{out}</strong></span>
          {run && <button type="button" className="quiet-link" aria-expanded={settings} onClick={() => setSettings(!settings)}>
            任务设置 <Icon name="chevron" size={14} />
          </button>}
        </div>
        {settings && run && <div className="rx-settings">
          源目录 · {run.source}<br />
          同时处理 · {run.payload.max_workers} 个文件<br />
          轨道设置 · {trackSummary(run.payload)}
        </div>}
      </>}
    >
      {rows.length > 0 && <div className="status-tabs" role="group" aria-label="按文件状态筛选">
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
      {rows.length > 0 && !list.length && <p className="hint">当前没有这类文件。</p>}
      {list.map(({ name, i, pct, error, status: state, started_at, finished_at }) => {
        const active = state === 'running'
        const open = expanded === i
        const source = run?.payload.selected[i]
        const current = state === 'stopped' ? (started_at ? '已中断' : '未开始')
          : state === 'pending' ? '排队中' : active && job.cancelling ? '正在停止' : filters[state]
        return (
          <div className="rx-entry" key={i}>
            <button type="button" className="rx-line" aria-expanded={open} onClick={() => setExpanded(open ? null : i)}>
              <span className="rx-file"><ToolIcon slug="remux" size={32} />{name}</span>
              {active ? <span className="rx-percent"><Meter current={pct} total={100} label={name + ' 封装进度'} />{pct}%</span>
                : <span className="rx-hint">{error ? '查看失败原因' : started_at && finished_at && <Elapsed start={started_at} end={finished_at} />}</span>}
              <span className={'rx-state status-' + state}>
                {active ? <i /> : <Icon name={state === 'done' ? 'success' : state === 'failed' ? 'error' : state === 'pending' ? 'clock' : 'stopped'} size={15} />}
                {current}
              </span>
              <Icon name="chevron" size={15} />
            </button>
            {open && <div className="rx-info">
              {error && <>
                <p className="status-failed">{failureReason(error)}</p>
                <details><summary>FFmpeg 日志</summary><div className="rx-error">{error}</div></details>
              </>}
              <p>源文件 · {source ?? name}</p>
              {out && state !== 'failed' && <p>{state === 'done' ? '已输出' : '目标文件'} · {out.replace(/\/$/, '')}/{name}</p>}
              {source && run?.payload.external_sub_map?.[source] && <p>外挂字幕 · {run.payload.external_sub_map[source]}</p>}
              {state === 'pending' && <p>{job.cancelling ? '已请求停止，本文件不会开始。' : `已有 ${counts.running} 个文件在处理，有空位后会自动开始。`}</p>}
              {state === 'stopped' && started_at && <p>停止时已处理到 {pct}%，本文件未完成。</p>}
              {active && run && <p>轨道设置 · {trackSummary(run.payload)}</p>}
              {active && started_at && <Elapsed start={started_at} />}
              {!live && source && state !== 'done' &&
                <Button size="sm" onClick={() => onNew(source)}>用此文件新建任务</Button>}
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
  useToolActivity(scanning ? 'running' : null, '正在扫描视频', folder)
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
      {error && <div className="note error" role="alert">{error}</div>}
      {snapshot ? <Batch key={snapshot.id} job={snapshot} run={run?.id === snapshot.id ? run : null} onNew={reset} />
        : running ? <ProgressPanel status="running" title="正在提交封装任务" /> : (
          <div className="rx-form">
            <div className="rx-source">
              <fieldset disabled={scanning}>
                <FolderField label="源目录" value={folder} onChange={path => {
                  setFolder(path)
                  setScanned(false)
                  setSelected([])
                  setVideos([])
                  setError(null)
                }} placeholder="选择包含视频的文件夹" startDir="~/Desktop" />
              </fieldset>
              <Button onClick={scan} disabled={scanning || !folder.trim()} loading={scanning}>
                <Icon name="search" size={15} />{scanned ? '重新扫描' : '扫描视频'}
              </Button>
            </div>
            {scanning && <ProgressPanel status="running" title="正在扫描视频" />}
            {scanned && !videos.length && <p className="hint">目录中未找到可封装的视频。</p>}
            <div className="rx-output-row">
              <FolderField label="输出目录" value={outFolder} onChange={setOutFolder} startDir="~/Desktop" />
              <label className="rx-field">同时处理
                <select value={workers} className="control" onChange={e => setWorkers(Number(e.target.value))}>
                  {Array.from({ length: 8 }, (_, i) => <option key={i} value={i+1}>{i+1} 个文件</option>)}
                </select>
              </label>
            </div>
            <details className="rx-tracks">
              <summary>轨道与字幕<span>轨道编号从 0 开始</span></summary>
              <div className="rx-options">
                <div>
                  <label className="check"><input type="checkbox" checked={includeVideo} onChange={e => setIncludeVideo(e.target.checked)} />保留视频</label>
                  {includeVideo && <TrackIndex label="视频轨编号" value={videoIdx} change={setVideoIdx} />}
                </div>
                <div>
                  <label className="rx-field">音频
                    <select className="control" value={audio} onChange={e => setAudio(e.target.value as typeof audio)}>
                      <option value="single">单条音轨</option><option value="multiple">多条音轨</option><option value="none">不保留音频</option>
                    </select>
                  </label>
                  {audio === 'single' && <TrackIndex label="音轨编号" value={audioIdx} change={setAudioIdx} />}
                  {audio === 'multiple' && <label className="rx-field">音轨编号，用逗号分隔
                    <input className="control" value={audioMulti} onChange={e => setAudioMulti(e.target.value)} placeholder="0,1" />
                  </label>}
                </div>
                <div>
                  <label className="check"><input type="checkbox" checked={includeSubtitle} onChange={e => setIncludeSubtitle(e.target.checked)} />保留内嵌字幕</label>
                  {includeSubtitle && <TrackIndex label="字幕轨编号" value={subIdx} change={setSubIdx} />}
                  {(includeSubtitle || useExternalSub) && <label className="rx-field">字幕语言标记
                    <input className="control" value={subLang} onChange={e => setSubLang(e.target.value)} />
                  </label>}
                </div>
              </div>
              <label className="check"><input type="checkbox" checked={useExternalSub} onChange={e => setUseExternalSub(e.target.checked)} />优先使用同名外挂字幕</label>
              {useExternalSub && <>
                <FolderField label="字幕目录" value={subFolder} onChange={setSubFolder} placeholder="留空使用源目录" startDir={folder || '~/Desktop'} />
                {matchError && <div className="note error">{matchError}</div>}
                {matches.length > 0 && <table className="table">
                  <thead><tr><th>视频</th><th>外挂字幕</th></tr></thead>
                  <tbody>{matches.map(m => <tr key={m.video}><td>{baseName(m.video)}</td><td>{m.subtitle ? baseName(m.subtitle) : '未匹配'}</td></tr>)}</tbody>
                </table>}
              </>}
            </details>
            {videos.length > 0 && !scanning && <section>
              <div className="row space-between">
                <h2>选择文件 <small>已选 {selectedPaths.length} / {videos.length}</small></h2>
                <Button size="sm" variant="ghost" onClick={() => setSelected(selectedPaths.length === videos.length ? [] : videos.map(v => v.path))}>
                  {selectedPaths.length === videos.length ? '取消全选' : '全选'}
                </Button>
              </div>
              <div className="rx-choices">
                {videos.map(v => <label className="check" key={v.path}>
                  <input type="checkbox" checked={selectedSet.has(v.path)} onChange={e => setSelected(e.target.checked ? [...selected, v.path] : selected.filter(p => p !== v.path))} />
                  <ToolIcon slug="remux" size={28} />{v.name}
                </label>)}
              </div>
            </section>}
            {ffmpegReady === false && <div className="note warn">未找到 FFmpeg，请安装 <code>brew install ffmpeg</code> 后重新加载。</div>}
            {!validTracks && <div role="alert" className="note warn">轨道编号需要填写非负整数，多条音轨用逗号分隔。</div>}
            {noTracks && !matching && <div role="alert" className="note warn">每个视频至少需要保留一条轨道。</div>}
            <div className="row">
              <Button variant="primary" disabled={!canStart} onClick={startRemux}>
                {matching ? '正在匹配字幕…' : '开始封装' + (selectedPaths.length ? ' ' + selectedPaths.length + ' 个文件' : '')}
              </Button>
              <span className="hint">无损封装，保留原文件名和扩展名。输出目录中的同名文件会被覆盖。</span>
            </div>
          </div>
        )}
    </div>
  )
}
