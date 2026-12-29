import React, { useState, useRef, useEffect } from 'react';
import { ChevronDown, Check, Zap } from 'lucide-react';
import './ModelSelector.css';

interface ModelSelectorProps {
    models: string[];
    selectedModel: string;
    onModelChange: (modelId: string) => void;
}

const ModelSelector: React.FC<ModelSelectorProps> = ({ models, selectedModel, onModelChange }) => {
    const [isOpen, setIsOpen] = useState(false);
    const dropdownRef = useRef<HTMLDivElement>(null);

    const options = [{ id: '', name: 'Automatic', description: 'Choose an available model' },
        ...models.map(id => ({ id, name: id, description: 'Prefer when available' }))];
    const activeModel = options.find(m => m.id === selectedModel) || options[0];

    useEffect(() => {
        const handleClickOutside = (event: MouseEvent) => {
            if (dropdownRef.current && !dropdownRef.current.contains(event.target as Node)) {
                setIsOpen(false);
            }
        };
        document.addEventListener('mousedown', handleClickOutside);
        return () => document.removeEventListener('mousedown', handleClickOutside);
    }, []);

    return (
        <div className="model-selector-container" ref={dropdownRef}>
            <button 
                className="model-selector-button" 
                onClick={() => setIsOpen(!isOpen)}
                type="button"
            >
                <div className="model-selector-button-content">
                    <Zap size={14} />
                    <span className="model-selector-name">{activeModel.name}</span>
                </div>
                <ChevronDown size={16} className={`chevron ${isOpen ? 'open' : ''}`} />
            </button>

            {isOpen && (
                <div className="model-selector-dropdown">
                    <div className="model-section">
                        <div className="model-section-title">Gemini</div>
                        {options.map(model => (
                            <div
                                key={model.id}
                                className={`model-option ${selectedModel === model.id ? 'selected' : ''}`}
                                onClick={() => { onModelChange(model.id); setIsOpen(false); }}
                            >
                                <div className="model-option-left">
                                    <div className="check-placeholder">
                                        {selectedModel === model.id && <Check size={14} />}
                                    </div>
                                    <div className="model-option-details">
                                        <span className="model-title">{model.name}</span>
                                        <span className="model-desc">
                                            — {model.description}
                                        </span>
                                    </div>
                                </div>
                                <div className="model-option-right">
                                    <span className="model-cost">1 credit</span>
                                </div>
                            </div>
                        ))}
                    </div>
                </div>
            )}
        </div>
    );
};

export default ModelSelector;
