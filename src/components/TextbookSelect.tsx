import { useRef, useState } from 'react';

interface CategoryInfo {
  id: string;
  name: string;
  icon: string;
  questionCount: number;
  topicCount: number;
  slug: string;
}

interface TextbookSelectProps {
  onSelect: (categoryId: string, slug: string) => void;
  onBack: () => void;
  categories: CategoryInfo[];
}

export default function TextbookSelect({ onSelect, onBack, categories }: TextbookSelectProps) {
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

  const totalTopics = categories.reduce((s, c) => s + c.topicCount, 0);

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
            className="text-text-muted hover:text-text text-sm font-medium"
          >
            &larr; 戻る
          </button>
          <h1 className="text-lg font-bold text-primary">
            📖 Textbook
          </h1>
        </div>
      </div>

      <div className="max-w-2xl mx-auto px-4 py-4 pb-24">
        <p className="text-sm text-text-muted mb-4">
          カテゴリを選んで学習ガイド・キーワード・試験TIPSを確認しましょう。
          合計 {totalTopics} トピック
        </p>

        <div className="grid grid-cols-1 gap-3">
          {categories.map((cat) => (
            <button
              key={cat.id}
              onClick={() => onSelect(cat.id, cat.slug)}
              className="flex items-center gap-3 p-4 bg-bg-card rounded-xl border border-border hover:shadow-md hover:border-primary transition-all text-left"
            >
              <span className="w-10 h-10 rounded-lg flex items-center justify-center text-lg bg-bg text-primary">
                {cat.icon}
              </span>
              <div className="flex-1 min-w-0">
                <h3 className="text-sm font-semibold text-primary">
                  {cat.name}
                </h3>
                <p className="text-xs text-text-muted">
                  {cat.questionCount} 問 ・ {cat.topicCount} トピック
                </p>
              </div>
              <span className="text-text-muted text-lg">
                &gt;
              </span>
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
