/** Link to the Atom feed of official notices for a disease, a country, or everything. Shown only when the feed
 *  exists (a feed is written once at least one official notice names the disease or country). */
import { dataUrl } from '../lib/app';
import { getOptional } from '../lib/data';
import { t } from '../lib/i18n';
import { placeName } from '../lib/series';
import { diseaseName, useAsync } from './Layout';
import { useApp } from './SourceChip';

let index: Promise<{ diseases: string[]; places: string[] } | null> | null = null;
export function loadFeedIndex() { index ??= getOptional<{ diseases: string[]; places: string[] }>('feeds/index.json'); return index; }

export function feedUrl(kind: 'disease' | 'place' | 'all', id?: string): string {
  return dataUrl(kind === 'all' ? 'feeds/all.xml' : `feeds/${kind}/${id}.xml`);
}

export function FeedLink({ kind, id, name }: { kind: 'disease' | 'place' | 'all'; id?: string; name?: string }) {
  const idx = useAsync(loadFeedIndex, []);
  const exists = kind === 'all' ? !!idx.data : kind === 'disease' ? idx.data?.diseases.includes(id!) : idx.data?.places.includes(id!);
  if (!exists) return null;
  return (
    <p class="small feedlink" data-testid="feed-link">
      <a href={feedUrl(kind, id)} type="application/atom+xml">{kind === 'all' ? t('watch.feedAll') : t('feed.subscribe', { name: name ?? id })}</a>
      {' '}<span class="muted">{t('feed.what')}</span>
    </p>
  );
}

/** The feeds of an outbreak's disease and countries, with a heading. Nothing at all when none of them exists. */
export function FeedSection({ disease, places }: { disease: string; places: string[] }) {
  const { core } = useApp();
  const idx = useAsync(loadFeedIndex, []);
  if (!idx.data || !(idx.data.diseases.includes(disease) || places.some((c) => idx.data!.places.includes(c)))) return null;
  return (
    <section class="card"><h2>{t('feed.title')}</h2>
      <FeedLink kind="disease" id={disease} name={diseaseName(core, disease)} />
      {places.map((c) => <FeedLink key={c} kind="place" id={c} name={placeName(core, c)} />)}
    </section>
  );
}
