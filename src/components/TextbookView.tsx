import { useState, useMemo, useRef } from 'react';

interface HowToStep {
  step: string;
  detail: string;
}

interface TextbookTopic {
  topicId: string;
  title: string;
  summary: string;
  howTo: (HowToStep | string)[];
  keywords: string[];
  examTip: string;
  illustration?: string;
}

interface TextbookViewProps {
  topics: TextbookTopic[];
  title: string;
  category: string;
  onBack: () => void;
  onPractice: (categoryName: string) => void;
}

export default function TextbookView({ topics, title, category, onBack, onPractice }: TextbookViewProps) {
  const [searchTerm, setSearchTerm] = useState('');
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<'all' | 'list' | 'search'>('all');

  const filteredTopics = useMemo(() => {
    if (!searchTerm.trim()) return topics;
    const term = searchTerm.toLowerCase();
    return topics.filter(
      (t) =>
        t.title.toLowerCase().includes(term) ||
        t.summary.toLowerCase().includes(term) ||
        t.keywords.some((k) => k.toLowerCase().includes(term))
    );
  }, [topics, searchTerm]);

  const toggleExpand = (id: string) => {
    setExpandedId((prev) => (prev === id ? null : id));
  };

  const touchStartRef = useRef<{ x: number; y: number } | null>(null);

  const handleTouchStart = (e: React.TouchEvent) => {
    touchStartRef.current = { x: e.touches[0].clientX, y: e.touches[0].clientY };
  };

  const handleTouchEnd = (e: React.TouchEvent) => {
    if (!touchStartRef.current) return;
    const dx = e.changedTouches[0].clientX - touchStartRef.current.x;
    const dy = e.changedTouches[0].clientY - touchStartRef.current.y;
    touchStartRef.current = null;
    if (Math.abs(dx) > 80 && Math.abs(dx) > Math.abs(dy) * 1.5 && dx > 0) {
      onBack();
    }
  };

  return (
    <div
      className="min-h-screen bg-bg"
      onTouchStart={handleTouchStart}
      onTouchEnd={handleTouchEnd}
    >
      <div className="sticky top-0 z-10 bg-bg-card border-b border-border shadow-sm">
        <div className="max-w-2xl mx-auto px-4 py-3 flex items-center gap-3">
          <button
            onClick={onBack}
            className="text-text-muted hover:text-text text-sm font-medium px-3 py-1.5 -ml-3 rounded-lg hover:bg-bg-hover transition-colors"
          >
            &larr; 戻る
          </button>
          <h1 className="text-lg font-bold text-primary flex-1 truncate">
            {title}
          </h1>
        </div>
        <div className="max-w-2xl mx-auto px-4 pb-3 flex gap-2">
          {(['all', 'list', 'search'] as const).map((tab) => (
            <button
              key={tab}
              onClick={() => {
                setActiveTab(tab);
                if (tab !== 'search') setSearchTerm('');
              }}
              className={`px-3 py-1 rounded-full text-xs font-medium transition-colors ${
                activeTab === tab
                  ? 'bg-primary text-white'
                  : 'bg-bg text-text-muted hover:text-text'
              }`}
            >
              {tab === 'all' ? '全て' : tab === 'list' ? '一覧' : '検索'}
            </button>
          ))}
        </div>
        {activeTab === 'search' && (
          <div className="max-w-2xl mx-auto px-4 pb-3">
            <input
              type="text"
              placeholder="トピック・キーワードで検索..."
              value={searchTerm}
              onChange={(e) => setSearchTerm(e.target.value)}
              className="w-full px-3 py-2 rounded-lg border border-border bg-bg-card text-text text-sm focus:outline-none focus:ring-2 focus:ring-primary"
            />
          </div>
        )}
      </div>

      <div className="max-w-2xl mx-auto px-4 py-4 pb-24">
        <div className="mb-4">
          <button
            onClick={() => onPractice(category)}
            className="w-full py-3 bg-primary text-white font-semibold rounded-lg hover:opacity-90 transition-opacity"
          >
            このカテゴリの問題を解く
          </button>
        </div>

        {activeTab === 'search' ? (
          <>
            <p className="text-sm text-text-muted mb-3">
              {filteredTopics.length} / {topics.length} トピック
            </p>
            {filteredTopics.length === 0 ? (
              <p className="text-center text-text-muted py-8">
                該当するトピックが見つかりません。
              </p>
            ) : (
              filteredTopics.map((topic) => (
                <TopicCard
                  key={topic.topicId}
                  topic={topic}
                  isExpanded={expandedId === topic.topicId}
                  onToggle={() => toggleExpand(topic.topicId)}
                />
              ))
            )}
          </>
        ) : activeTab === 'list' ? (
          <div className="space-y-1">
            {topics.map((topic) => (
              <button
                key={topic.topicId}
                onClick={() => {
                  setExpandedId(topic.topicId);
                  setActiveTab('all');
                  window.scrollTo({ top: 0, behavior: 'smooth' });
                }}
                className="w-full text-left px-3 py-2 rounded-lg hover:bg-bg-hover transition-colors flex items-center gap-2"
              >
                <span className="text-xs text-text-muted font-mono">
                  {topic.topicId}
                </span>
                <span className="text-sm text-text flex-1">
                  {topic.title}
                </span>
              </button>
            ))}
          </div>
        ) : (
          <div className="space-y-3">
            {expandedId ? (
              <TopicDetail
                topic={topics.find((t) => t.topicId === expandedId)!}
                onCollapse={() => setExpandedId(null)}
              />
            ) : (
              topics.map((topic) => (
                <TopicCard
                  key={topic.topicId}
                  topic={topic}
                  isExpanded={false}
                  onToggle={() => toggleExpand(topic.topicId)}
                />
              ))
            )}
          </div>
        )}
      </div>
    </div>
  );
}

function TopicCard({
  topic,
  isExpanded,
  onToggle,
}: {
  topic: TextbookTopic;
  isExpanded: boolean;
  onToggle: () => void;
}) {
  return (
    <div className="bg-bg-card rounded-xl border border-border overflow-hidden hover:shadow-md transition-shadow">
      <div className="px-4 py-3 cursor-pointer" onClick={onToggle}>
        <div className="flex items-start justify-between gap-2">
          <div className="flex-1 min-w-0">
            <div className="flex items-center gap-2 mb-1">
              <span className="text-xs font-mono text-primary bg-bg px-1.5 py-0.5 rounded">
                {topic.topicId}
              </span>
              <h3 className="text-sm font-semibold text-primary truncate">
                {topic.title}
              </h3>
            </div>
            <p className="text-xs text-text-muted line-clamp-2">
              {topic.summary}
            </p>
          </div>
          <span className={`text-text-muted transition-transform text-lg ${isExpanded ? 'rotate-180' : ''}`}>
            &#9660;
          </span>
        </div>
        {!isExpanded && (
          <div className="flex flex-wrap gap-1 mt-2 items-center">
            {topic.keywords.slice(0, 3).map((kw) => (
              <span
                key={kw}
                className="text-xs bg-bg text-text-muted px-2 py-0.5 rounded-full"
              >
                {kw}
              </span>
            ))}
            {topic.keywords.length > 3 && (
              <span className="text-xs text-text-muted">
                +{topic.keywords.length - 3}
              </span>
            )}
          </div>
        )}
      </div>
      {isExpanded && (
        <div className="px-4 pb-4 border-t border-border">
          {topic.illustration && (
            <div className="mt-3 rounded-xl overflow-hidden border border-border">
              <img
                src={topic.illustration}
                alt={topic.title}
                className="w-full h-auto"
                loading="lazy"
              />
            </div>
          )}
          <TopicDetailContent topic={topic} />
        </div>
      )}
    </div>
  );
}

function TopicDetail({
  topic,
  onCollapse,
}: {
  topic: TextbookTopic;
  onCollapse: () => void;
}) {
  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2">
        <button
          onClick={(e) => { e.stopPropagation(); onCollapse(); }}
          className="text-sm text-text-muted hover:text-text px-2 py-1 -ml-2 rounded-lg hover:bg-bg-hover transition-colors"
        >
          &larr; 一覧に戻る
        </button>
        <span className="text-xs font-mono text-primary bg-bg px-1.5 py-0.5 rounded">
          {topic.topicId}
        </span>
      </div>

      <h2 className="text-xl font-bold text-primary">
        {topic.title}
      </h2>
      {topic.illustration && (
        <div className="rounded-xl overflow-hidden border border-border">
          <img
            src={topic.illustration}
            alt={topic.title}
            className="w-full h-auto"
            loading="lazy"
          />
        </div>
      )}
      <p className="text-sm text-text leading-relaxed">
        {topic.summary}
      </p>

      <TopicDetailContent topic={topic} />
    </div>
  );
}

function TopicDetailContent({ topic }: { topic: TextbookTopic }) {
  const [expandedSteps, setExpandedSteps] = useState<Set<number>>(new Set());

  const normalizedSteps = topic.howTo.map((s) =>
    typeof s === 'string' ? { step: s, detail: '' } : s
  );
  const hasDetails = normalizedSteps.some((s) => s.detail);

  const toggleStep = (idx: number) => {
    setExpandedSteps((prev) => {
      const next = new Set(prev);
      if (next.has(idx)) next.delete(idx);
      else next.add(idx);
      return next;
    });
  };

  return (
    <div className="space-y-4 mt-3">
      {/* How-to Section */}
      <div>
        <h4 className="text-sm font-semibold text-primary mb-2">
          📝 理解のステップ
        </h4>
        <ol className="space-y-2">
          {normalizedSteps.map((s, i) => (
            <li key={i} className="text-sm">
              <div
                className={`flex gap-2 items-start ${hasDetails && s.detail ? 'cursor-pointer' : ''}`}
                onClick={() => hasDetails && s.detail && toggleStep(i)}
              >
                <span className="flex-shrink-0 w-5 h-5 rounded-full bg-primary/20 text-primary flex items-center justify-center text-xs font-bold mt-0.5">
                  {i + 1}
                </span>
                <span className="flex-1 text-text leading-relaxed">
                  {s.step}
                  {hasDetails && s.detail && (
                    <span className="ml-1 text-text-muted text-xs">
                      {expandedSteps.has(i) ? '▲' : '▼'}
                    </span>
                  )}
                </span>
              </div>
              {expandedSteps.has(i) && s.detail && (
                <div className="ml-7 mt-1.5 pl-3 border-l-2 border-primary/30">
                  <p className="text-xs text-text-muted leading-relaxed">
                    {s.detail}
                  </p>
                </div>
              )}
            </li>
          ))}
        </ol>
      </div>

      {/* Keywords */}
      <div>
        <h4 className="text-sm font-semibold text-primary mb-2">
          🔑 キーワード
        </h4>
        <div className="flex flex-wrap gap-1.5">
          {topic.keywords.map((kw) => (
            <span
              key={kw}
              className="text-xs bg-primary/10 text-primary px-2 py-1 rounded-full font-medium"
            >
              {kw}
            </span>
          ))}
        </div>
      </div>

      {/* Exam Tip */}
      <div className="bg-amber-900/20 border border-amber-700/30 rounded-lg p-3">
        <h4 className="text-sm font-semibold text-amber-400 mb-1">
          💡 宅建試験対策
        </h4>
        <p className="text-xs text-amber-300/80 leading-relaxed">
          {topic.examTip}
        </p>
      </div>
    </div>
  );
}
