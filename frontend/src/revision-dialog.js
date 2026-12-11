// QI-001 revision assessment dialog (plan "Revision assessment dialog" 2026-11-22).
// One scrollable modal: context, the change, the Annex A.1 questions, the computed result,
// disposition of the old revision, override and confirmation. The server re-checks everything;
// evaluate() here only drives the live result panel and must mirror backend/app/qi_rules.py.
import { escapeHtml } from './escape.js';
import { addItemRevision, fetchRevisionQuestionnaire } from './api.js';

export const DISPOSITIONS = ['Use up', 'Rework', 'Scrap', 'Return to supplier', 'Hold'];
const AMBER_DISPOSITIONS = ['Rework', 'Scrap', 'Return to supplier'];
const ANSWERS = [['yes', 'Yes'], ['no', 'No'], ['not_sure', 'Not sure']];
const RESULT_TEXT = {
  green: 'New revision is correct.',
  amber: 'Revision allowed only if old stock is withdrawn (Rework, Scrap or Return to supplier).',
  red: 'New PN required.',
  software: 'Software revision: no form-fit-function questions.'
};

/** Mirror of qi_rules.evaluate_assessment for display. */
export function evaluate(questionnaire, answers) {
  const prefix = questionnaire.item.category_prefix;
  const released = questionnaire.item.lifecycle_state === 'Released';
  const enforcement = questionnaire.enforcement || 'released_only';
  if (prefix === '60') return { result: 'software', binding: true, missing: [], allowed: DISPOSITIONS };
  const ids = questionnaire.questions.map(q => q.id).filter(id => id !== 'coexist');
  const missing = ids.filter(id => !answers[id]);
  if (missing.length) return { result: null, missing, allowed: DISPOSITIONS };
  const flagged = id => answers[id] === 'yes' || answers[id] === 'not_sure';
  let result = 'green';
  if (ids.includes('mpn') && flagged('mpn')) result = 'red';
  else if (['q1', 'q2', 'q3', 'q4', 'q5', 'q6'].some(flagged)) result = 'red';
  else if (flagged('q7')) result = 'amber';
  let binding = enforcement === 'always' || released;
  if (result === 'red' && !binding) {
    if (!answers.coexist) return { result, missing: ['coexist'], allowed: DISPOSITIONS };
    binding = flagged('coexist');
  }
  return { result, binding, missing: [], allowed: result === 'amber' ? AMBER_DISPOSITIONS : DISPOSITIONS };
}

export function violation(evaluation, disposition) {
  if (!evaluation.binding) return null;
  if (evaluation.result === 'red') return 'The assessment says a new PN is required.';
  if (evaluation.result === 'amber' && !AMBER_DISPOSITIONS.includes(disposition)) {
    return `A one-way change allows only ${AMBER_DISPOSITIONS.join(', ')} for the old stock.`;
  }
  return null;
}

function ensureModal() {
  let modal = document.getElementById('add-revision-modal');
  if (modal) return modal;
  modal = document.createElement('div');
  modal.id = 'add-revision-modal';
  modal.className = 'modal-overlay';
  modal.style.display = 'none';
  document.body.appendChild(modal);
  return modal;
}

function questionHtml(q) {
  const coexist = q.id === 'coexist';
  return `
    <fieldset class="rev-question" data-qid="${q.id}" style="border: 1px solid var(--border-color, #ddd); border-radius: 6px; padding: 0.5rem 0.75rem; margin: 0 0 0.6rem;${coexist ? ' display: none;' : ''}">
      <legend style="font-size: 0.8rem; padding: 0 0.25rem;">${escapeHtml(q.id.toUpperCase())}</legend>
      <div style="margin-bottom: 0.35rem;">${escapeHtml(q.text)}</div>
      ${ANSWERS.map(([value, label]) => `
        <label style="margin-right: 1rem; cursor: pointer;">
          <input type="radio" name="rev-${q.id}" value="${value}"${q.prefill === value ? ' checked' : ''}> ${label}
        </label>`).join('')}
    </fieldset>`;
}

function render(modal, qn) {
  const wu = qn.where_used || {};
  const list = arr => (arr && arr.length ? arr.map(escapeHtml).join(', ') : 'none');
  modal.innerHTML = `
    <div class="modal-card" style="max-width: 680px; width: 95vw;">
      <div class="modal-header">
        <h2>New Revision: QI-001 assessment</h2>
        <button id="btn-close-add-revision" class="btn-close">&times;</button>
      </div>
      <div class="modal-body" style="padding: 1rem 0; overflow-y: auto; max-height: calc(90vh - 140px);">
        <section style="margin-bottom: 1rem;">
          <h3 style="margin: 0 0 0.4rem; font-size: 1rem;">1. Context</h3>
          <p id="add-revision-summary" style="margin: 0 0 0.25rem;">${escapeHtml(qn.item.full_pn)} (${escapeHtml(qn.item.lifecycle_state || 'no state')}) will become Superseded and its parent assemblies and work instructions will use the new revision.</p>
          <p style="margin: 0; font-size: 0.85rem;">Used in: ${list(wu.parents)}. Top products: ${list(wu.top_products)}. Work-instruction steps: ${wu.wi_steps || 0}.${qn.item.patient_contacting ? ' <strong>Patient contacting.</strong>' : ''}</p>
        </section>
        <section style="margin-bottom: 1rem;">
          <h3 style="margin: 0 0 0.4rem; font-size: 1rem;">2. The change</h3>
          <textarea id="add-revision-description" class="form-input" rows="2" placeholder="What changes, and why" style="width: 100%; margin-bottom: 0.5rem;"></textarea>
          <input type="text" id="add-revision-change-ref" class="form-input" placeholder="Change reference: CR/PR/ECO number or short reason, plus the date" style="width: 100%;">
        </section>
        <section style="margin-bottom: 1rem;" ${qn.questions.length ? '' : 'hidden'}>
          <h3 style="margin: 0 0 0.4rem; font-size: 1rem;">3. Questions</h3>
          ${qn.questions.map(questionHtml).join('')}
        </section>
        <section style="margin-bottom: 1rem;">
          <h3 style="margin: 0 0 0.4rem; font-size: 1rem;">4. Result</h3>
          <div id="add-revision-result" style="padding: 0.6rem 0.8rem; border-radius: 6px; background: #eee;">Answer the questions.</div>
        </section>
        <section style="margin-bottom: 1rem;">
          <h3 style="margin: 0 0 0.4rem; font-size: 1rem;">5. Old revision stock</h3>
          <select id="add-revision-disposition" class="form-input">
            <option value="">Choose a disposition…</option>
            ${DISPOSITIONS.map(d => `<option value="${d}">${d}</option>`).join('')}
          </select>
          <div id="add-revision-override-wrap" style="display: none; margin-top: 0.5rem;">
            <div id="add-revision-violation" style="font-size: 0.85rem; margin-bottom: 0.25rem;"></div>
            <textarea id="add-revision-override" class="form-input" rows="2" placeholder="Justification for going against the assessment" style="width: 100%;"></textarea>
          </div>
        </section>
        <section>
          <h3 style="margin: 0 0 0.4rem; font-size: 1rem;">6. Confirm</h3>
          <label style="cursor: pointer;"><input type="checkbox" id="add-revision-confirm"> I have checked the assessment</label>
        </section>
        <p id="add-revision-error" style="color: var(--danger, #c0392b); margin: 0.75rem 0 0; display: none;"></p>
      </div>
      <div class="modal-footer" style="display: flex; justify-content: flex-end; gap: 1rem; width: 100%;">
        <button id="btn-cancel-add-revision" class="btn btn-secondary">Cancel</button>
        <button id="btn-confirm-add-revision" class="btn btn-gold">Create revision</button>
      </div>
    </div>`;
}

const RESULT_COLORS = { green: '#d4edda', amber: '#fff3cd', red: '#f8d7da', software: '#d6e9f8' };

/**
 * Opens the dialog for `item`. onCreated(newItem) runs after the revision exists;
 * onError(message) reports a failure to load the questions.
 */
export async function openRevisionDialog(item, { onCreated, onError, isBusy = () => false, setBusy = () => {} } = {}) {
  if (!item) return;
  let qn;
  try {
    qn = await fetchRevisionQuestionnaire(item.id);
  } catch (err) {
    if (onError) onError(err.message);
    return;
  }
  const modal = ensureModal();
  render(modal, qn);
  const $ = id => modal.querySelector(`#${id}`);
  const answers = {};
  qn.questions.forEach(q => { if (q.prefill) answers[q.id] = q.prefill; });

  const errorEl = $('add-revision-error');
  const showError = msg => { errorEl.textContent = msg; errorEl.style.display = 'block'; };
  let current = evaluate(qn, answers);

  const refresh = () => {
    current = evaluate(qn, answers);
    const coexist = modal.querySelector('[data-qid="coexist"]');
    if (coexist) coexist.style.display = current.missing.includes('coexist') || answers.coexist ? '' : 'none';
    const panel = $('add-revision-result');
    if (!current.result || current.missing.length) {
      panel.style.background = '#eee';
      panel.textContent = current.missing.includes('coexist') && current.result
        ? 'Development item with a red result: answer the last question.'
        : 'Answer every question to see the result.';
    } else {
      panel.style.background = RESULT_COLORS[current.result];
      panel.innerHTML = `<strong>${escapeHtml(RESULT_TEXT[current.result])}</strong>` +
        (current.result === 'red' && !current.binding ? ' Advisory for a development item: a revision is allowed.' : '');
    }
    const select = $('add-revision-disposition');
    const v = current.missing.length ? null : violation(current, select.value);
    $('add-revision-override-wrap').style.display = v ? 'block' : 'none';
    $('add-revision-violation').textContent = v ? `${v} A justification is required to continue.` : '';
  };

  modal.querySelectorAll('input[type="radio"]').forEach(r => r.addEventListener('change', () => {
    answers[r.name.replace(/^rev-/, '')] = r.value;
    refresh();
  }));
  $('add-revision-disposition').addEventListener('change', refresh);
  refresh();

  modal.style.display = 'flex';
  modal.offsetHeight; // force reflow
  modal.classList.add('open');

  const close = () => {
    modal.classList.remove('open');
    setTimeout(() => { modal.style.display = 'none'; }, 300);
  };
  $('btn-cancel-add-revision').onclick = close;
  $('btn-close-add-revision').onclick = close;
  modal.onclick = e => { if (e.target === modal) close(); };

  const btnConfirm = $('btn-confirm-add-revision');
  btnConfirm.onclick = async () => {
    if (isBusy()) return;
    errorEl.style.display = 'none';
    const description = $('add-revision-description').value.trim();
    const changeReference = $('add-revision-change-ref').value.trim();
    const oldDisposition = $('add-revision-disposition').value;
    const override = $('add-revision-override').value.trim();
    if (!description) return showError('Describe the change.');
    if (!changeReference) return showError('Give a change reference (CR/PR/ECO number or a short reason).');
    if (current.missing.length) return showError('Answer every question.');
    if (!oldDisposition) return showError('Choose what happens to the old revision\'s stock.');
    if (violation(current, oldDisposition) && !override) return showError('Give a justification for going against the assessment.');
    if (!$('add-revision-confirm').checked) return showError('Tick "I have checked the assessment".');

    const original = btnConfirm.innerHTML;
    btnConfirm.disabled = true;
    btnConfirm.innerHTML = 'Creating…';
    setBusy(true);
    try {
      const newItem = await addItemRevision(item.id, {
        oldDisposition,
        changeReference,
        assessment: { change_description: description, answers, override: override || null, confirmed_by_user: true }
      });
      close();
      if (onCreated) onCreated(newItem);
    } catch (err) {
      showError(`Failed to create revision: ${err.message}`);
    } finally {
      btnConfirm.disabled = false;
      btnConfirm.innerHTML = original;
      setBusy(false);
    }
  };
}
