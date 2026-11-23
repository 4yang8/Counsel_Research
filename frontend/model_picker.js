'use strict';
// Keep the selected value equal to the served model ID for requests and saved drafts.
window.modelPicker = function(select) {
  const custom = new Option('직접 입력…', '');
  custom.dataset.customModel = 'true';
  const input = document.createElement('input');
  input.type = 'text';
  input.placeholder = '서버에 등록된 모델 ID';
  input.setAttribute('aria-label', '생성 모델 ID 직접 입력');
  input.spellcheck = false;
  input.hidden = true;
  select.after(input);
  select.add(custom);

  function set(value) {
    const preset = [...select.options].find(o => o !== custom && o.value === value);
    if (preset) {
      preset.selected = true;
    } else {
      input.value = value;
      custom.value = value;
      custom.selected = true;
    }
    input.hidden = !custom.selected;
  }
  select.addEventListener('change', () => {
    input.hidden = !custom.selected;
    if (custom.selected) input.focus();
  });
  input.addEventListener('input', () => {
    custom.value = input.value.trim();
    select.dispatchEvent(new Event('input', {bubbles:true}));
  });
  function presets(models, value) {
    select.replaceChildren(...models.map(id => new Option(id, id)), custom);
    set(value);
  }
  return {input, set, presets};
};
