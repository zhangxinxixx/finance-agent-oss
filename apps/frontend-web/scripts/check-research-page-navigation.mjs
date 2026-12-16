import assert from 'node:assert/strict';
import { hookRunner, loader, React } from './strategy-test-harness.mjs';

let location = { pathname: '/knowledge/method-1', search: '?q=USD&topic=实际利率&type=method&view=citations&filter=a&filter=b' };
const navigations = [];
const runner = hookRunner('@/hooks/useKnowledgePageState', 'useKnowledgePageState', {
  'react-router-dom': {
    useLocation: () => location,
    useParams: () => ({ knowledgeId: location.pathname.startsWith('/knowledge/') ? decodeURIComponent(location.pathname.slice(11)) : undefined }),
    useSearchParams: () => [new URLSearchParams(location.search)],
    useNavigate: () => (target, options) => { navigations.push([target, options]); location = target; },
  },
});
let state = runner.render(); runner.flush();
assert.equal(state.search, 'USD'); assert.equal(state.topic, '实际利率');
assert.equal(state.typeTab, 'method'); assert.equal(state.detailTab, 'citations');
state.handleStatusFilter('待复核'); state = runner.render(); runner.flush();
assert.equal(location.pathname, '/knowledge'); assert.equal(state.selectedId, null);
assert.equal(new URLSearchParams(location.search).get('view'), null);
assert.deepEqual(new URLSearchParams(location.search).getAll('filter'), ['a', 'b']);
state.setSearch('黄金'); state = runner.render();
assert.equal(state.search, '黄金'); assert.equal(navigations.at(-1)[1].replace, true);
state.handleSelectItem('method/2'); state = runner.render(); runner.flush();
assert.equal(location.pathname, '/knowledge/method%2F2');
assert.equal(state.status, '待复核'); assert.equal(state.search, '黄金');
state.setDetailTab('validation'); state = runner.render();
assert.equal(state.detailTab, 'validation');
const saved = { ...location };
location = { pathname: '/knowledge', search: '?type=unknown&view=unknown&ops=unknown' };
state = runner.render(); runner.flush();
assert.equal(state.typeTab, 'all'); assert.equal(state.detailTab, 'overview'); assert.equal(state.opsTab, 'pinned');
location = saved; state = runner.render(); runner.flush();
assert.equal(state.detailTab, 'validation'); assert.equal(state.search, '黄金');
runner.unmount();

const { ResearchPageTabs } = loader()('@/components/shared/ResearchPageTabs');
const items = [{ key: 'a', label: '联动' }, { key: 'b', label: '政策' }, { key: 'c', label: '风险' }];
let selected, focused;
const element = ResearchPageTabs({ items, value: 'a', label: '研究分区', onChange: value => { selected = value; } });
const buttons = React.Children.toArray(element.props.children);
buttons[0].props.onKeyDown({ key: 'End', preventDefault() {}, currentTarget: { parentElement: { querySelectorAll: () => items.map((_, index) => ({ focus() { focused = index; } })) } } });
assert.equal(selected, 'c'); assert.equal(focused, 2);
assert.equal(buttons[0].props['aria-current'], 'page');
console.log('Research navigation PASS: URL-backed methods search, filters, selected item and detail view, reload/back state, unknown UI enum parameters, repeated query preservation and keyboard section navigation. Offline only; no API writes.');
