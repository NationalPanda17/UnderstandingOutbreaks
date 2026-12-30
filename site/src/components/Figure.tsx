import { useState } from 'preact/hooks';
import { citationDetails, resolveFigure, savedCitation } from '../lib/figure';
import { copyText, download, type Row } from '../lib/exporters';
import { absoluteUrl } from '../lib/app';
import { t } from '../lib/i18n';
import { useApp } from './SourceChip';
import { useAsync, Loading } from './Layout';

export function figureLink(locale: string, row: Row) {
  const query = new URLSearchParams({ record: String(row.record_id), release: String(row.snapshot_id) });
  return absoluteUrl(`/${locale}/cite?${query}`);
}

export function FigureCopy({ row, text, link }: { row: Row; text: string; link: string }) {
  const [status,setStatus] = useState('');
  const json = JSON.stringify(savedCitation(row,text,link),null,2);
  async function copy(value: string) {
    setStatus(await copyText(value) ? t('action.copied') : t('figure.failed'));
  }
  return <>
    <div class="btnrow">
      <button type="button" class="btn small" onClick={() => copy(json)}>{t('figure.json')}</button>
      <button type="button" class="btn small" onClick={() => download('citation-' + row.snapshot_id + '.json',json,'application/json')}>{t('figure.save')}</button>
    </div>
    <span role="status">{status}</span>
    {status === t('figure.failed') && <textarea readOnly aria-label={t('figure.json')} value={json} />}
  </>;
}

export function FigureLookup({record, release}: {record:string; release:string}) {
  const {core,route} = useApp();
  const result = useAsync(() => resolveFigure(core,record,release),[core,record,release]);
  const [status,setStatus] = useState('');
  if (result.loading) return <Loading />;
  const row = result.data;
  if (!row) return <p role="status">{t('figure.unavailable')} <code>{record} · {release}</code></p>;
  const link = figureLink(route.locale,row);
  const text = [citationDetails(row), row.quote,
    row.metadata === 'unavailable' && t('figure.archive'), row.change_type === 'revised' && t('figure.reason'),link]
    .filter(x => x !== undefined && x !== false && x !== null).join(' · ');
  return <section>
    <pre class="citebox" tabIndex={0}>{text}</pre>
    <button type="button" class="btn small" onClick={async () => setStatus(await copyText(text) ? t('action.copied') : t('figure.failed'))}>{t('citep.copyText')}</button>
    <span role="status">{status}</span>
    <FigureCopy row={row} text={text} link={link} />
  </section>;
}
