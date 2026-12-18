"use client";

import { useState, useEffect, useRef } from "react";
import { ChevronDown, Check, ImageIcon, VideoIcon } from "lucide-react";
import { motion, AnimatePresence } from "framer-motion";

interface MediaModel {
    id: string;
    name: string;
    provider: string;
    model_id: string;
    api_type: string;
    description?: string;
    available: boolean;
}

interface ModalityConfig {
    models: MediaModel[];
    current: string;
}

interface MediaModelsConfig {
    image: ModalityConfig;
    video: ModalityConfig;
}

type Modality = "image" | "video";

const MODALITY_META: Record<Modality, { icon: React.ReactNode; label: string; bgActive: string; bgHover: string; text: string; ring: string }> = {
    image: {
        icon: <ImageIcon className="w-3 h-3" />,
        label: "图片模型",
        bgActive: "bg-[var(--nav-active-fill)]",
        bgHover: "hover:bg-[var(--chrome-rail-bg)]",
        text: "text-[color:var(--accent)]",
        ring: "ring-[color:var(--separator-subtle)]",
    },
    video: {
        icon: <VideoIcon className="w-3 h-3" />,
        label: "视频模型",
        bgActive: "bg-[var(--nav-active-fill)]",
        bgHover: "hover:bg-[var(--chrome-rail-bg)]",
        text: "text-[color:var(--accent)]",
        ring: "ring-[color:var(--separator-subtle)]",
    },
};

export default function MediaModelSelector({
    modality: propModality = "all",
    compact = false,
    panelLayout = false,
}: {
    modality?: "image" | "video" | "all";
    compact?: boolean;
    /** 侧栏纵向排列 + 下拉向下展开 */
    panelLayout?: boolean;
}) {
    const [config, setConfig] = useState<MediaModelsConfig | null>(null);
    const [openModality, setOpenModality] = useState<Modality | null>(null);
    const [loading, setLoading] = useState(false);
    const containerRef = useRef<HTMLDivElement>(null);

    useEffect(() => {
        fetchModels();

        const handleClickOutside = (event: MouseEvent) => {
            if (containerRef.current && !containerRef.current.contains(event.target as Node)) {
                setOpenModality(null);
            }
        };
        document.addEventListener("mousedown", handleClickOutside);
        return () => {
            document.removeEventListener("mousedown", handleClickOutside);
        };
    }, []);

    const fetchModels = async () => {
        try {
            const res = await fetch("/api/config/media-models");
            const data = await res.json();
            if (!data._fallback) {
                setConfig(data);
            }
        } catch (error) {
            console.error("Failed to fetch media models:", error);
        }
    };

    const handleSelectModel = async (modality: Modality, modelId: string) => {
        if (loading) return;
        setLoading(true);
        try {
            const res = await fetch("/api/config/media-models", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ modality, model_id: modelId }),
            });
            const data = await res.json();
            if (data.status === "ok") {
                setConfig(prev => {
                    if (!prev) return prev;
                    return {
                        ...prev,
                        [modality]: { ...prev[modality], current: modelId },
                    };
                });
                setOpenModality(null);
            }
        } catch (error) {
            console.error("Failed to set media model:", error);
        } finally {
            setLoading(false);
        }
    };

    const getCurrentModelName = (modality: Modality): string => {
        if (!config) return "...";
        const mod = config[modality];
        const allModels = mod?.models || [];

        const currentModel = allModels.find(m => m.id === mod?.current);
        if (currentModel) {
            return currentModel.available ? currentModel.name : `${currentModel.name}（未配置密钥）`;
        }

        if (allModels.length > 0) {
            return "未选中";
        }
        return "暂无模型";
    };

    if (!config) return null;

    const displayedModalities = (["image", "video"] as Modality[]).filter(m => propModality === "all" || m === propModality);

    const menuBelow = compact || panelLayout;

    return (
        <div
            ref={containerRef}
            className={`relative flex ${panelLayout ? "w-full flex-col gap-3" : compact ? "flex-nowrap items-center gap-1.5 shrink-0" : "flex-wrap items-start gap-2"}`}
        >
            {displayedModalities.map(modality => {
                const meta = MODALITY_META[modality];
                const isOpen = openModality === modality;
                const models = config[modality]?.models || [];

                return (
                    <div
                        key={modality}
                        className={`relative min-w-0 shrink-0 ${
                            panelLayout
                                ? "w-full max-w-none"
                                : compact
                                  ? "max-w-[8.5rem] sm:max-w-[10rem]"
                                  : "max-w-[min(100%,11rem)] sm:max-w-[13rem]"
                        }`}
                    >
                        <button
                            type="button"
                            title={`${meta.label} · ${getCurrentModelName(modality)}`}
                            onClick={() => setOpenModality(isOpen ? null : modality)}
                        className={
                            compact
                                ? `flex h-9 w-full items-center gap-1 rounded-lg border px-1.5 text-left text-xs transition-colors ${
                                          isOpen
                                              ? `${meta.bgActive} ${meta.text} border-transparent`
                                              : "border-slate-200 bg-white text-slate-700 hover:border-slate-300 hover:bg-slate-50"
                                      }`
                                : panelLayout
                                  ? `
                                flex w-full items-start gap-1.5 px-2.5 py-2 rounded-xl text-left min-w-0
                                text-[11px] font-medium transition-colors border
                                ${isOpen
                                    ? `${meta.bgActive} ${meta.text} ring-1 ${meta.ring} border-transparent`
                                    : `text-[color:var(--foreground)] bg-[var(--card-bg)] border-[color:var(--separator-subtle)] hover:bg-[var(--chrome-rail-bg)]`
                                }
                            `
                                  : `
                                flex w-full items-start gap-1.5 px-2.5 py-2 rounded-xl text-left min-w-0
                                text-[11px] font-medium transition-all border
                                ${isOpen
                                    ? `${meta.bgActive} ${meta.text} ring-1 ${meta.ring} border-transparent`
                                    : `text-slate-600 bg-white border-slate-200 hover:border-slate-300 ${meta.bgHover}`
                                }
                            `
                        }
                        >
                            <span className={`shrink-0 ${isOpen ? meta.text : "text-[color:var(--label-secondary)]"} ${compact ? "" : "mt-0.5"}`}>{meta.icon}</span>
                            {compact ? (
                                <span className={`min-w-0 flex-1 truncate font-medium ${isOpen ? meta.text : "text-[color:var(--foreground)]"}`}>
                                    {getCurrentModelName(modality)}
                                </span>
                            ) : (
                                <span className="min-w-0 flex-1 flex flex-col gap-0.5">
                                    <span className={`text-[10px] font-medium leading-none ${isOpen ? meta.text : "text-[color:var(--label-secondary)]"}`}>
                                        {meta.label}
                                    </span>
                                    <span className={`font-semibold leading-snug break-words whitespace-normal ${isOpen ? meta.text : "text-[color:var(--foreground)]"}`}>
                                        {getCurrentModelName(modality)}
                                    </span>
                                </span>
                            )}
                            <ChevronDown className={`h-3 w-3 shrink-0 transition-transform ${compact ? "" : "mt-0.5"} ${isOpen ? "rotate-180" : ""}`} />
                        </button>

                        {/* 向上弹出的下拉菜单 */}
                        <AnimatePresence>
                            {isOpen && (
                                <motion.div
                                    initial={{ opacity: 0, y: menuBelow ? -8 : 8 }}
                                    animate={{ opacity: 1, y: 0 }}
                                    exit={{ opacity: 0, y: menuBelow ? -8 : 8 }}
                                    transition={{ duration: 0.12 }}
                                    className={`absolute left-0 z-[120] w-72 overflow-hidden rounded-xl border border-[color:var(--separator-subtle)] bg-[var(--card-bg)] shadow-lg sm:w-[min(20rem,calc(100vw-2rem))] ${
                                        menuBelow ? "top-full mt-2" : "bottom-full mb-2"
                                    }`}
                                >
                                    {/* 标题栏 */}
                                    <div className={`border-b border-[color:var(--separator-subtle)] px-3 py-2 bg-[var(--chrome-rail-bg)]`}>
                                        <div className={`flex items-center gap-1.5 text-xs font-bold ${meta.text}`}>
                                            {meta.icon}
                                            <span>选择{meta.label}</span>
                                        </div>
                                    </div>

                                    {/* 模型列表 */}
                                    <div className="max-h-56 overflow-y-auto p-1.5">
                                        {models.length === 0 ? (
                                            <div className="px-3 py-4 text-center text-xs text-[color:var(--label-secondary)]">暂无模型</div>
                                        ) : (
                                            models.map(model => {
                                                const isCurrent = config[modality].current === model.id;
                                                const isAvailable = model.available;
                                                return (
                                                    <button
                                                        key={model.id}
                                                        type="button"
                                                        disabled={loading}
                                                        onClick={() => handleSelectModel(modality, model.id)}
                                                        className={`
                                                            w-full flex items-center justify-between px-2.5 py-2 rounded-lg
                                                            text-left transition-colors text-xs
                                                            ${isCurrent
                                                                ? `${meta.bgActive} ${meta.text}`
                                                                : "text-[color:var(--foreground)] hover:bg-[var(--chrome-rail-bg)]"
                                                            }
                                                        `}
                                                    >
                                                        <div className="flex flex-col gap-0.5 min-w-0 flex-1">
                                                            <span className={`font-medium truncate ${isCurrent ? "font-semibold" : ""}`}>
                                                                {model.name}
                                                            </span>
                                                            <span className="truncate text-[10px] text-[color:var(--label-secondary)]">
                                                                {model.provider} · {model.model_id}
                                                            </span>
                                                        </div>
                                                        <div className="ml-2 flex shrink-0 items-center gap-1">
                                                            {!isAvailable && (
                                                                <span className="rounded bg-[var(--chrome-rail-bg)] px-1.5 py-0.5 text-[10px] text-[color:var(--foreground)] ring-1 ring-[color:var(--separator-subtle)]">
                                                                    未配置密钥
                                                                </span>
                                                            )}
                                                            {isCurrent && <Check className={`h-3.5 w-3.5 ${meta.text}`} />}
                                                        </div>
                                                    </button>
                                                );
                                            })
                                        )}
                                    </div>
                                </motion.div>
                            )}
                        </AnimatePresence>
                    </div>
                );
            })}
        </div>
    );
}
