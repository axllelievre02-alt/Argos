const $ = (selector) => document.querySelector(selector);
const chatMessages = $("#chat-messages");
const chatForm = $("#chat-form");
const chatInput = $("#chat-input");
const sendButton = $("#send-button");
const webSearchToggle = $("#web-search-toggle");
const workspaceSearchToggle = $("#workspace-search-toggle");
const appNotice = $("#app-notice");
const missionStatusLabels = {
  planned: "À faire",
  in_progress: "En cours",
  completed: "Terminée",
};
const stepStatusLabels = {
  pending: "À faire",
  in_progress: "En cours",
  completed: "Terminée",
  blocked: "Bloquée",
};
const evaluationVerdictLabels = {
  supported: "Résultat étayé par les notes",
  partially_supported: "Résultat partiellement étayé",
  insufficient_evidence: "Éléments insuffisants",
};
let activeConversationId = null;
let conversations = [];
let latestStatus = null;
let capturedScreen = null;

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
  });
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.error || `Erreur ${response.status}`);
  return payload;
}

function showNotice(message, isError = false) {
  appNotice.textContent = message;
  appNotice.classList.toggle("error", isError);
  appNotice.classList.remove("hidden");
}

function renderAssistantText(container, text) {
  const urlPattern = /https?:\/\/[^\s<>"']+/g;
  let position = 0;
  for (const match of text.matchAll(urlPattern)) {
    const rawUrl = match[0];
    const url = rawUrl.replace(/[),.;!?]+$/, "");
    const punctuation = rawUrl.slice(url.length);
    container.append(document.createTextNode(text.slice(position, match.index)));
    try {
      const parsed = new URL(url);
      if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
        throw new TypeError("Unsupported link protocol");
      }
      const link = document.createElement("a");
      link.href = parsed.href;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = url;
      container.append(link, document.createTextNode(punctuation));
    } catch {
      container.append(document.createTextNode(rawUrl));
    }
    position = match.index + rawUrl.length;
  }
  container.append(document.createTextNode(text.slice(position)));
}

function renderMessages(messages) {
  chatMessages.replaceChildren();
  if (!messages.length) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.innerHTML = '<div class="empty-icon">✳</div><h2>Bonjour, je suis ARGOS.</h2><p>Ton assistant personnel, indépendant de son modèle. Commence une conversation ou enregistre des informations dans sa mémoire.</p>';
    chatMessages.append(empty);
    return;
  }
  for (const message of messages) {
    const row = document.createElement("article");
    row.className = `message ${message.role}`;
    const avatar = document.createElement("div");
    avatar.className = "avatar";
    avatar.textContent = message.role === "user" ? "VOUS" : "A";
    const body = document.createElement("div");
    body.className = "message-body";
    const role = document.createElement("div");
    role.className = "message-role";
    role.textContent = message.role === "user" ? "Vous" : "ARGOS";
    if (message.role === "assistant" && message.mode && message.model) {
      const metadata = document.createElement("small");
      metadata.className = "message-model";
      metadata.textContent = `${message.mode} · ${message.model}`;
      role.append(" · ", metadata);
    }
    const content = document.createElement("div");
    if (message.role === "assistant") {
      renderAssistantText(content, message.content);
    } else {
      content.textContent = message.content;
    }
    body.append(role, content);
    if (
      message.role === "assistant"
      && Number.isInteger(message.id)
      && message.id > 0
      && message.model
    ) {
      const feedback = document.createElement("div");
      feedback.className = "message-feedback";
      for (const [rating, label] of [[1, "Utile"], [-1, "Pas utile"]]) {
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = label;
        button.setAttribute("aria-label", `${label} : évaluer la réponse d'ARGOS`);
        button.setAttribute(
          "aria-pressed",
          String(message.feedback === rating),
        );
        button.classList.toggle("selected", message.feedback === rating);
        button.addEventListener("click", async () => {
          try {
            await api("/api/feedback", {
              method: "POST",
              body: JSON.stringify({ message_id: message.id, rating }),
            });
            await loadActiveConversation();
            await loadStatus();
          } catch (error) {
            showNotice(error.message, true);
          }
        });
        feedback.append(button);
      }
      body.append(feedback);
    }
    row.append(avatar, body);
    chatMessages.append(row);
  }
  chatMessages.scrollTop = chatMessages.scrollHeight;
}

function renderConversations() {
  const list = $("#conversation-list");
  list.replaceChildren();
  for (const conversation of conversations) {
    const item = document.createElement("div");
    item.className = "conversation-item";
    item.classList.toggle("active", conversation.id === activeConversationId);
    const select = document.createElement("button");
    select.type = "button";
    select.className = "conversation-select";
    select.textContent = conversation.title;
    select.title = conversation.title;
    select.addEventListener("click", () => selectConversation(conversation.id));
    const rename = document.createElement("button");
    rename.type = "button";
    rename.className = "conversation-delete";
    rename.textContent = "…";
    rename.title = "Renommer cette conversation";
    rename.setAttribute("aria-label", `Renommer ${conversation.title}`);
    rename.addEventListener("click", async () => {
      const title = window.prompt("Nouveau titre :", conversation.title);
      if (title === null || !title.trim()) return;
      try {
        const result = await api(`/api/conversations/${conversation.id}`, {
          method: "POST",
          body: JSON.stringify({ title: title.trim() }),
        });
        conversations = result.conversations;
        renderConversations();
      } catch (error) { showNotice(error.message, true); }
    });
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "conversation-delete";
    remove.textContent = "×";
    remove.title = "Supprimer cette conversation";
    remove.setAttribute("aria-label", `Supprimer ${conversation.title}`);
    remove.addEventListener("click", async () => {
      if (!window.confirm(`Supprimer « ${conversation.title} » et son historique ?`)) return;
      try {
        const result = await api(`/api/conversations/${conversation.id}`, { method: "DELETE" });
        conversations = result.conversations;
        if (conversation.id === activeConversationId) {
          activeConversationId = conversations[0].id;
          await loadActiveConversation();
        }
        renderConversations();
      } catch (error) { showNotice(error.message, true); }
    });
    item.append(select, rename, remove);
    list.append(item);
  }
}

async function loadActiveConversation() {
  const { messages } = await api(`/api/history?conversation_id=${activeConversationId}`);
  renderMessages(messages);
  renderConversations();
}

async function selectConversation(conversationId) {
  activeConversationId = conversationId;
  try {
    await loadActiveConversation();
  } catch (error) { showNotice(error.message, true); }
}

async function createConversation() {
  try {
    const result = await api("/api/conversations", {
      method: "POST",
      body: JSON.stringify({}),
    });
    conversations = result.conversations;
    activeConversationId = result.id;
    renderMessages([]);
    renderConversations();
    $("#page-title").textContent = "Conversation";
    document.querySelectorAll(".tab").forEach((item) =>
      item.classList.toggle("active", item.dataset.panel === "chat"),
    );
    document.querySelectorAll(".panel").forEach((item) =>
      item.classList.toggle("active", item.id === "panel-chat"),
    );
    chatInput.focus();
  } catch (error) { showNotice(error.message, true); }
}

function emptyList(container, text) {
  const item = document.createElement("div");
  item.className = "empty-list";
  item.textContent = text;
  container.replaceChildren(item);
}

async function loadMemories() {
  const { memories } = await api("/api/memories");
  const list = $("#memory-list");
  if (!memories.length) return emptyList(list, "Aucune mémoire enregistrée pour le moment.");
  list.replaceChildren();
  for (const memory of memories) {
    const card = document.createElement("article");
    card.className = "data-card";
    const head = document.createElement("div");
    head.className = "data-card-head";
    const text = document.createElement("div");
    const title = document.createElement("h3");
    title.textContent = memory.key;
    const value = document.createElement("p");
    value.textContent = memory.value;
    const date = document.createElement("div");
    date.className = "meta";
    date.textContent = new Date(memory.updated_at).toLocaleString("fr-FR");
    text.append(title, value, date);
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "delete-button";
    remove.textContent = "Supprimer";
    remove.addEventListener("click", async () => {
      try {
        await api(`/api/memories/${memory.id}`, { method: "DELETE" });
        await loadMemories();
      } catch (error) { showNotice(error.message, true); }
    });
    head.append(text, remove);
    card.append(head);
    list.append(card);
  }
}

async function loadKnowledge(query = "") {
  const { entries } = await api(`/api/knowledge?q=${encodeURIComponent(query)}`);
  const list = $("#knowledge-list");
  if (!entries.length) return emptyList(list, "Aucune connaissance ne correspond à la recherche.");
  list.replaceChildren();
  for (const entry of entries) {
    const card = document.createElement("article");
    card.className = "data-card";
    const head = document.createElement("div");
    head.className = "data-card-head";
    const text = document.createElement("div");
    const title = document.createElement("h3");
    title.textContent = entry.title;
    const content = document.createElement("p");
    content.textContent = entry.content;
    const meta = document.createElement("div");
    meta.className = "meta";
    meta.textContent = [entry.tags, new Date(entry.updated_at).toLocaleString("fr-FR")].filter(Boolean).join(" · ");
    text.append(title, content, meta);
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "delete-button";
    remove.textContent = "Supprimer";
    remove.addEventListener("click", async () => {
      try {
        await api(`/api/knowledge/${entry.id}`, { method: "DELETE" });
        await loadKnowledge($("#knowledge-search").value);
      } catch (error) { showNotice(error.message, true); }
    });
    head.append(text, remove);
    card.append(head);
    list.append(card);
  }
}

async function loadPersona() {
  const { persona, options } = await api("/api/persona");
  for (const [selector, values, selected] of [
    ["#persona-tone", options.tones, persona.tone],
    ["#persona-detail", options.details, persona.detail],
  ]) {
    const select = $(selector);
    select.replaceChildren();
    for (const value of values) {
      const option = document.createElement("option");
      option.value = value.id;
      option.textContent = value.label;
      option.selected = value.id === selected;
      select.append(option);
    }
  }
}

function renderWorkspaceEntries(entries, isSearch) {
  const list = $("#workspace-results");
  const preview = $("#file-preview");
  preview.classList.add("hidden");
  list.replaceChildren();
  if (!entries.length) return emptyList(list, "Aucun fichier ou résultat trouvé.");
  for (const entry of entries) {
    const row = document.createElement("div");
    row.className = "workspace-file-row";
    const button = document.createElement("button");
    button.type = "button";
    button.className = "workspace-file";
    button.textContent = isSearch ? `${entry.path}:${entry.line}` : entry.path;
    const detail = document.createElement("small");
    detail.textContent = isSearch ? entry.text : `${entry.size.toLocaleString("fr-FR")} octets`;
    button.append(detail);
    if (!isSearch) {
      button.addEventListener("click", async () => {
        try {
          const result = await api(`/api/tools/read?file=${encodeURIComponent(entry.path)}`);
          preview.textContent = result.content;
          preview.classList.remove("hidden");
        } catch (error) { showNotice(error.message, true); }
      });
      if (entry.path.toLowerCase().endsWith(".pdf")) {
        const ocrButton = document.createElement("button");
        ocrButton.type = "button";
        ocrButton.className = "action-button workspace-ocr-button";
        ocrButton.textContent = "OCR";
        ocrButton.setAttribute(
          "aria-label",
          `Extraire le texte avec OCR : ${entry.path}`,
        );
        ocrButton.addEventListener("click", async () => {
          ocrButton.disabled = true;
          ocrButton.textContent = "OCR…";
          try {
            const result = await api(
              `/api/tools/ocr?file=${encodeURIComponent(entry.path)}`,
            );
            preview.textContent = result.content;
            preview.classList.remove("hidden");
          } catch (error) {
            showNotice(error.message, true);
          } finally {
            ocrButton.disabled = false;
            ocrButton.textContent = "OCR";
          }
        });
        row.append(ocrButton);
      }
    }
    row.prepend(button);
    list.append(row);
  }
}

async function loadWorkspaceFiles() {
  const path = $("#workspace-path").value.trim() || ".";
  const result = await api(`/api/tools/files?path=${encodeURIComponent(path)}`);
  $("#workspace-root").textContent = `Dossier autorisé : ${result.workspace}`;
  renderWorkspaceEntries(result.files, false);
  await loadWorkspaceTrash();
}

function renderWorkspaceTrash(items) {
  const list = $("#workspace-trash-list");
  if (!items.length) return emptyList(list, "La corbeille ARGOS est vide.");
  list.replaceChildren();
  for (const item of items) {
    const card = document.createElement("article");
    card.className = "data-card";
    const heading = document.createElement("h3");
    heading.textContent = item.path;
    const detail = document.createElement("p");
    const date = new Date(item.deleted_at).toLocaleString("fr-FR");
    detail.textContent = `${item.size.toLocaleString("fr-FR")} octets · supprimé le ${date}`;
    const restore = document.createElement("button");
    restore.type = "button";
    restore.className = "action-button";
    restore.textContent = "Restaurer";
    restore.addEventListener("click", async () => {
      restore.disabled = true;
      try {
        const result = await api(`/api/trash/${item.id}/restore`, {
          method: "POST",
          body: JSON.stringify({}),
        });
        renderWorkspaceTrash(result.items);
        showNotice(`Fichier restauré : ${result.path}.`);
        await loadWorkspaceFiles();
      } catch (error) {
        showNotice(error.message, true);
        restore.disabled = false;
      }
    });
    card.append(heading, detail, restore);
    list.append(card);
  }
}

async function loadWorkspaceTrash() {
  const { items } = await api("/api/trash");
  renderWorkspaceTrash(items);
}

function renderActionProposal(container, proposal) {
  container.replaceChildren();
  const previewCard = document.createElement("div");
  previewCard.className = "mission-action-preview";
  const warning = document.createElement("p");
  warning.textContent = `${proposal.warning} Vérifie l’aperçu avant de confirmer.`;
  const target = document.createElement("strong");
  const targetType = ["write_file", "delete_file"].includes(proposal.kind)
    ? "Fichier"
    : "Cible";
  target.textContent = proposal.path
    ? `${targetType} : ${proposal.path}`
    : "Tests du projet";
  const preview = document.createElement("pre");
  preview.textContent = proposal.preview;
  const buttons = document.createElement("div");
  buttons.className = "mission-action-buttons";
  const approve = document.createElement("button");
  approve.type = "button";
  approve.className = "primary-button";
  approve.textContent = "Confirmer cette action";
  const cancel = document.createElement("button");
  cancel.type = "button";
  cancel.className = "delete-button";
  cancel.textContent = "Refuser";
  approve.addEventListener("click", async () => {
    approve.disabled = true;
    cancel.disabled = true;
    try {
      const result = await api(`/api/actions/${encodeURIComponent(proposal.id)}/approve`, {
        method: "POST",
        body: JSON.stringify({ approved: true }),
      });
      renderMissions(result.missions);
      const outcome = result.action.kind === "delete_file"
        ? "Fichier placé dans la corbeille ARGOS. Tu peux le restaurer depuis l’onglet Fichiers."
        : result.result.verified
          ? "Action exécutée et résultat vérifié."
          : `Le contrôle a échoué (code ${result.result.exit_code}). Détails enregistrés dans la note de l’étape.`;
      showNotice(outcome, !result.result.verified);
    } catch (error) {
      showNotice(error.message, true);
      approve.disabled = false;
      cancel.disabled = false;
    }
  });
  cancel.addEventListener("click", async () => {
    approve.disabled = true;
    cancel.disabled = true;
    try {
      await api(`/api/actions/${encodeURIComponent(proposal.id)}/approve`, {
        method: "POST",
        body: JSON.stringify({ approved: false }),
      });
      container.replaceChildren();
      showNotice("Action refusée. Rien n’a été exécuté.");
    } catch (error) {
      showNotice(error.message, true);
      approve.disabled = false;
      cancel.disabled = false;
    }
  });
  buttons.append(approve, cancel);
  previewCard.append(warning, target, preview, buttons);
  container.append(previewCard);
}

function renderMissions(missions) {
  const list = $("#mission-list");
  if (!missions.length) {
    return emptyList(list, "Aucune mission. Décris un objectif pour créer un plan.");
  }
  list.replaceChildren();
  for (const mission of missions) {
    const card = document.createElement("article");
    card.className = "mission-card";
    const header = document.createElement("div");
    header.className = "mission-card-head";
    const heading = document.createElement("h3");
    heading.textContent = mission.title;
    const status = document.createElement("span");
    status.className = `mission-status ${mission.status}`;
    status.textContent = missionStatusLabels[mission.status] || mission.status;
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "delete-button";
    remove.textContent = "Supprimer";
    remove.addEventListener("click", async () => {
      if (!window.confirm(`Supprimer la mission « ${mission.title} » ?`)) return;
      try {
        const result = await api(`/api/missions/${mission.id}`, { method: "DELETE" });
        renderMissions(result.missions);
      } catch (error) { showNotice(error.message, true); }
    });
    const saveProcedure = document.createElement("button");
    saveProcedure.type = "button";
    saveProcedure.className = "action-button";
    saveProcedure.textContent = "Enregistrer comme procédure";
    saveProcedure.hidden = mission.status !== "completed";
    saveProcedure.addEventListener("click", async () => {
      const title = window.prompt(
        "Nom de la procédure :",
        mission.title,
      );
      if (title === null) return;
      const description = window.prompt(
        "Description facultative :",
        mission.goal,
      );
      if (description === null) return;
      saveProcedure.disabled = true;
      try {
        const result = await api(
          `/api/missions/${mission.id}/procedures`,
          {
            method: "POST",
            body: JSON.stringify({ title, description }),
          },
        );
        renderMissions(result.missions);
        showNotice("Procédure enregistrée localement.");
      } catch (error) {
        showNotice(error.message, true);
        saveProcedure.disabled = false;
      }
    });
    header.append(heading, status, saveProcedure, remove);
    const goal = document.createElement("p");
    goal.className = "mission-goal";
    goal.textContent = mission.goal;
    let usedExperiences = null;
    if ((mission.used_experiences || []).length) {
      usedExperiences = document.createElement("section");
      usedExperiences.className = "used-experiences";
      const heading = document.createElement("h4");
      heading.textContent = "Expériences sélectionnées pour ce plan";
      usedExperiences.append(heading);
      for (const experience of mission.used_experiences) {
        const note = document.createElement("p");
        const source = document.createElement("strong");
        source.textContent = `${experience.source_mission_title} : `;
        note.append(source, document.createTextNode(experience.content));
        usedExperiences.append(note);
      }
    }
    let usedProcedures = null;
    if ((mission.used_procedures || []).length) {
      usedProcedures = document.createElement("section");
      usedProcedures.className = "used-procedures";
      const heading = document.createElement("h4");
      heading.textContent = "Procédures sélectionnées pour ce plan";
      usedProcedures.append(heading);
      for (const procedure of mission.used_procedures) {
        const item = document.createElement("p");
        const title = document.createElement("strong");
        title.textContent = `${procedure.title} : `;
        item.append(title, document.createTextNode(procedure.description || "Procédure réutilisée."));
        usedProcedures.append(item);
      }
    }
    const steps = document.createElement("div");
    steps.className = "mission-steps";
    for (const step of mission.steps) {
      const stepCard = document.createElement("section");
      stepCard.className = "mission-step";
      const stepTitle = document.createElement("h4");
      stepTitle.textContent = `Étape ${step.order} · ${step.title}`;
      const description = document.createElement("p");
      description.textContent = step.description;
      const controls = document.createElement("div");
      controls.className = "mission-step-controls";
      const statusLabel = document.createElement("label");
      statusLabel.textContent = "Statut";
      const statusSelect = document.createElement("select");
      for (const [value, label] of Object.entries(stepStatusLabels)) {
        const option = document.createElement("option");
        option.value = value;
        option.textContent = label;
        option.selected = value === step.status;
        statusSelect.append(option);
      }
      statusLabel.append(statusSelect);
      const resultLabel = document.createElement("label");
      resultLabel.textContent = "Résultat ou note";
      const resultInput = document.createElement("textarea");
      resultInput.rows = 2;
      resultInput.maxLength = 1000;
      resultInput.value = step.result;
      resultInput.placeholder = "Note ou résultat observé";
      resultLabel.append(resultInput);
      const save = document.createElement("button");
      save.type = "button";
      save.className = "primary-button";
      save.textContent = "Enregistrer";
      save.addEventListener("click", async () => {
        save.disabled = true;
        try {
          const result = await api(
            `/api/missions/${mission.id}/steps/${step.id}`,
            {
              method: "POST",
              body: JSON.stringify({
                status: statusSelect.value,
                result: resultInput.value,
              }),
            },
          );
          renderMissions(result.missions);
          showNotice("Étape mise à jour. Vérifie le résultat avant de la terminer.");
        } catch (error) { showNotice(error.message, true); }
        finally { save.disabled = false; }
      });
      controls.append(statusLabel, resultLabel, save);
      const actionArea = document.createElement("div");
      actionArea.className = "mission-action-area";
      const proposeAction = document.createElement("button");
      proposeAction.type = "button";
      proposeAction.className = "action-button";
      proposeAction.textContent = "Préparer une action";
      proposeAction.disabled = step.status === "completed";
      proposeAction.addEventListener("click", async () => {
        proposeAction.disabled = true;
        try {
          const proposal = await api(
            `/api/missions/${mission.id}/steps/${step.id}/action`,
            { method: "POST", body: JSON.stringify({}) },
          );
          renderActionProposal(actionArea, proposal);
        } catch (error) { showNotice(error.message, true); }
        finally { proposeAction.disabled = step.status === "completed"; }
      });
      actionArea.append(proposeAction);
      stepCard.append(stepTitle, description, controls, actionArea);
      steps.append(stepCard);
    }
    const experienceSection = document.createElement("section");
    experienceSection.className = "mission-experiences";
    const experienceHeading = document.createElement("h4");
    experienceHeading.textContent = "Expériences de cette mission";
    experienceSection.append(experienceHeading);
    for (const experience of mission.experiences || []) {
      const entry = document.createElement("article");
      entry.className = "mission-experience";
      const content = document.createElement("p");
      content.textContent = experience.content;
      const metadata = document.createElement("small");
      metadata.textContent = new Date(experience.created_at).toLocaleString("fr-FR");
      const removeExperience = document.createElement("button");
      removeExperience.type = "button";
      removeExperience.className = "delete-button";
      removeExperience.textContent = "Supprimer";
      removeExperience.addEventListener("click", async () => {
        if (!window.confirm("Supprimer ce retour d’expérience ?")) return;
        try {
          const result = await api(`/api/experiences/${experience.id}`, {
            method: "DELETE",
          });
          renderMissions(result.missions);
          showNotice("Retour d’expérience supprimé.");
        } catch (error) { showNotice(error.message, true); }
      });
      entry.append(content, metadata, removeExperience);
      experienceSection.append(entry);
    }
    if (mission.status === "completed") {
      const experienceForm = document.createElement("form");
      experienceForm.className = "experience-form";
      const experienceLabel = document.createElement("label");
      experienceLabel.textContent = "Qu’as-tu appris ou que faudrait-il retenir ?";
      const experienceInput = document.createElement("textarea");
      experienceInput.name = "content";
      experienceInput.rows = 3;
      experienceInput.maxLength = 1000;
      experienceInput.required = true;
      experienceInput.placeholder = "Retour d’expérience (1000 caractères maximum)";
      experienceLabel.append(experienceInput);
      const saveExperience = document.createElement("button");
      saveExperience.type = "submit";
      saveExperience.className = "primary-button";
      saveExperience.textContent = "Enregistrer l’expérience";
      experienceForm.append(experienceLabel, saveExperience);
      experienceForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        saveExperience.disabled = true;
        try {
          const result = await api(`/api/missions/${mission.id}/experiences`, {
            method: "POST",
            body: JSON.stringify({ content: experienceInput.value }),
          });
          renderMissions(result.missions);
          showNotice("Retour d’expérience enregistré localement.");
        } catch (error) {
          showNotice(error.message, true);
          saveExperience.disabled = false;
        }
      });
      experienceSection.append(experienceForm);
    } else {
      const pending = document.createElement("p");
      pending.className = "experience-pending";
      pending.textContent = "Termine la mission pour enregistrer un retour d’expérience.";
      experienceSection.append(pending);
    }
    const evaluationSection = document.createElement("section");
    evaluationSection.className = "mission-evaluations";
    const evaluationHeading = document.createElement("h4");
    evaluationHeading.textContent = "Auto-évaluations indicatives";
    evaluationSection.append(evaluationHeading);
    for (const evaluation of mission.evaluations || []) {
      const entry = document.createElement("article");
      entry.className = "mission-evaluation";
      const verdict = document.createElement("strong");
      verdict.textContent = evaluationVerdictLabels[evaluation.verdict]
        || "Verdict inconnu";
      const metadata = document.createElement("small");
      metadata.textContent = `${evaluation.model} · ${new Date(evaluation.created_at).toLocaleString("fr-FR")}`;
      const removeEvaluation = document.createElement("button");
      removeEvaluation.type = "button";
      removeEvaluation.className = "delete-button";
      removeEvaluation.textContent = "Supprimer";
      removeEvaluation.addEventListener("click", async () => {
        if (!window.confirm("Supprimer cette auto-évaluation ?")) return;
        try {
          const result = await api(`/api/evaluations/${evaluation.id}`, {
            method: "DELETE",
          });
          renderMissions(result.missions);
          showNotice("Auto-évaluation supprimée.");
        } catch (error) { showNotice(error.message, true); }
      });
      entry.append(verdict, metadata, removeEvaluation);
      for (const [label, key] of [
        ["Synthèse", "summary"],
        ["Éléments pris en compte", "evidence"],
        ["Incertitudes", "uncertainties"],
        ["À améliorer la prochaine fois", "next_time"],
      ]) {
        const detail = document.createElement("p");
        const title = document.createElement("strong");
        title.textContent = `${label} : `;
        detail.append(title, document.createTextNode(evaluation[key]));
        entry.append(detail);
      }
      evaluationSection.append(entry);
    }
    if (mission.status === "completed") {
      const evaluationNotice = document.createElement("p");
      evaluationNotice.className = "evaluation-notice";
      evaluationNotice.textContent = (
        "Cette appréciation du modèle repose sur les notes enregistrées; "
        + "elle ne vérifie pas indépendamment l’exécution."
      );
      const evaluate = document.createElement("button");
      evaluate.type = "button";
      evaluate.className = "action-button";
      evaluate.textContent = "Évaluer les résultats";
      evaluate.addEventListener("click", async () => {
        evaluate.disabled = true;
        try {
          const result = await api(`/api/missions/${mission.id}/evaluations`, {
            method: "POST",
            body: JSON.stringify({}),
          });
          renderMissions(result.missions);
          showNotice("Auto-évaluation enregistrée. Elle ne modifie pas le statut de la mission.");
        } catch (error) {
          showNotice(error.message, true);
          evaluate.disabled = false;
        }
      });
      evaluationSection.append(evaluationNotice, evaluate);
    } else {
      const pending = document.createElement("p");
      pending.className = "experience-pending";
      pending.textContent = "Termine la mission pour demander une auto-évaluation.";
      evaluationSection.append(pending);
    }
    const correctionSection = document.createElement("section");
    correctionSection.className = "mission-corrections";
    const correctionHeading = document.createElement("h4");
    correctionHeading.textContent = "Propositions de correction contrôlée";
    correctionSection.append(correctionHeading);
    for (const correction of mission.corrections || []) {
      const entry = document.createElement("article");
      entry.className = "mission-correction";
      const metadata = document.createElement("small");
      metadata.textContent = `${correction.model} · ${new Date(correction.created_at).toLocaleString("fr-FR")}`;
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "delete-button";
      remove.textContent = "Supprimer";
      remove.addEventListener("click", async () => {
        if (!window.confirm("Supprimer cette proposition de correction ?")) return;
        try {
          const result = await api(`/api/corrections/${correction.id}`, {
            method: "DELETE",
          });
          renderMissions(result.missions);
          showNotice("Proposition de correction supprimée.");
        } catch (error) { showNotice(error.message, true); }
      });
      entry.append(metadata, remove);
      for (const [label, key] of [
        ["Synthèse", "summary"],
        ["Cause probable", "root_cause"],
        ["Incertitudes", "uncertainties"],
      ]) {
        const detail = document.createElement("p");
        const title = document.createElement("strong");
        title.textContent = `${label} : `;
        detail.append(title, document.createTextNode(correction[key]));
        entry.append(detail);
      }
      const nextSteps = document.createElement("ol");
      for (const step of correction.next_steps) {
        const item = document.createElement("li");
        item.textContent = `${step.title} — ${step.description}`;
        nextSteps.append(item);
      }
      entry.append(nextSteps);
      if (correction.applied_mission_id) {
        const applied = document.createElement("p");
        applied.textContent = `Mission corrective créée (#${correction.applied_mission_id}).`;
        entry.append(applied);
      } else {
        const replan = document.createElement("button");
        replan.type = "button";
        replan.className = "primary-button";
        replan.textContent = "Créer une mission corrective";
        replan.addEventListener("click", async () => {
          if (!window.confirm(
            "Créer une nouvelle mission à partir de cette proposition, sans exécuter ses étapes ?"
          )) return;
          replan.disabled = true;
          try {
            const result = await api(
              `/api/corrections/${correction.id}/replan`,
              { method: "POST", body: JSON.stringify({}) },
            );
            renderMissions(result.missions);
            showNotice(
              `Mission corrective créée (#${result.applied_mission_id}). Aucune étape n’a été exécutée.`,
            );
          } catch (error) {
            showNotice(error.message, true);
            replan.disabled = false;
          }
        });
        entry.append(replan);
      }
      correctionSection.append(entry);
    }
    const eligibleForCorrection = mission.steps.some((step) =>
      step.status === "blocked"
      || step.status === "in_progress"
      || (step.status === "completed" && /erreur/i.test(step.result))
    );
    if (eligibleForCorrection) {
      const notice = document.createElement("p");
      notice.className = "evaluation-notice";
      notice.textContent = "La proposition décrit une correction possible mais ne modifie rien automatiquement.";
      const analyze = document.createElement("button");
      analyze.type = "button";
      analyze.className = "action-button";
      analyze.textContent = "Analyser l’échec";
      analyze.addEventListener("click", async () => {
        analyze.disabled = true;
        try {
          const result = await api(`/api/missions/${mission.id}/correction`, {
            method: "POST",
            body: JSON.stringify({}),
          });
          renderMissions(result.missions);
          showNotice("Analyse de correction enregistrée sans modifier les étapes.");
        } catch (error) {
          showNotice(error.message, true);
          analyze.disabled = false;
        }
      });
      correctionSection.append(notice, analyze);
    }
    card.append(header, goal);
    if (usedExperiences) card.append(usedExperiences);
    if (usedProcedures) card.append(usedProcedures);
    card.append(steps, experienceSection, evaluationSection, correctionSection);
    list.append(card);
  }
}

async function loadMissions() {
  const { missions } = await api("/api/missions");
  renderMissions(missions);
}

async function loadProcedures(query = "") {
  const { procedures } = await api("/api/procedures");
  const normalized = query.trim().toLocaleLowerCase();
  const filtered = normalized
    ? procedures.filter((procedure) => {
        const text = [
          procedure.title,
          procedure.description,
          ...procedure.steps.flatMap((step) => [step.title, step.description]),
        ].join(" ").toLocaleLowerCase();
        return text.includes(normalized);
      })
    : procedures;
  const list = $("#procedure-list");
  list.replaceChildren();
  if (!filtered.length) {
    return emptyList(list, "Aucune procédure enregistrée.");
  }
  for (const procedure of filtered) {
    const card = document.createElement("article");
    card.className = "card";
    const title = document.createElement("h3");
    title.textContent = procedure.title;
    const description = document.createElement("p");
    description.textContent = procedure.description || "Procédure sans description.";
    card.append(title, description);
    const stats = procedure.stats || {};
    const metrics = document.createElement("p");
    metrics.className = "procedure-stats";
    const rate = stats.success_rate === null || stats.success_rate === undefined
      ? "non mesuré"
      : `${stats.success_rate}%`;
    metrics.textContent =
      `Utilisations : ${stats.attempts || 0} · Réussites : ${stats.completed || 0} `
      + `· Blocages : ${stats.blocked || 0} · Taux : ${rate}`;
    card.append(metrics);
    for (const step of procedure.steps) {
      const item = document.createElement("p");
      item.className = "procedure-step";
      item.textContent = `${step.order}. ${step.title} — ${step.description}`;
      card.append(item);
    }
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "delete-button";
    remove.textContent = "Supprimer";
    remove.addEventListener("click", async () => {
      if (!window.confirm(`Supprimer la procédure « ${procedure.title} » ?`)) return;
      try {
        await api(`/api/procedures/${procedure.id}`, { method: "DELETE" });
        await loadProcedures($("#procedure-search").value);
        showNotice("Procédure supprimée.");
      } catch (error) { showNotice(error.message, true); }
    });
    card.append(remove);
    list.append(card);
  }
}

function populateExperimentCandidates() {
  const status = latestStatus;
  const mode = $("#experiment-mode").value;
  const select = $("#experiment-candidate");
  select.replaceChildren();
  const baseline = status && status.mode_models[mode];
  const candidates = status
    ? status.models.filter((model) => model !== baseline)
    : [];
  if (!candidates.length) {
    const option = document.createElement("option");
    option.value = "";
    option.textContent = "Aucun autre modèle installé";
    option.disabled = true;
    option.selected = true;
    select.append(option);
    select.disabled = true;
    $("#experiment-run-button").disabled = true;
    return;
  }
  for (const model of candidates) {
    const option = document.createElement("option");
    option.value = model;
    option.textContent = model;
    select.append(option);
  }
  select.disabled = false;
  $("#experiment-run-button").disabled = false;
}

function renderModelExperiments(experiments) {
  const list = $("#model-experiment-list");
  list.replaceChildren();
  if (!experiments.length) {
    return emptyList(list, "Aucune comparaison enregistrée.");
  }
  const decisionLabels = {
    pending: "En attente de ta décision",
    baseline: "Modèle de référence conservé",
    candidate: "Modèle candidat adopté",
    inconclusive: "Résultat non concluant",
  };
  const caseRatingLabels = {
    baseline: "Référence meilleure",
    candidate: "Candidat meilleur",
    tie: "Égalité",
  };
  for (const experiment of experiments) {
    const mode = latestStatus.modes.find((item) => item.id === experiment.mode);
    const card = document.createElement("article");
    card.className = "data-card experiment-card";
    const heading = document.createElement("h3");
    heading.textContent =
      `${mode ? mode.label : experiment.mode} · ${experiment.baseline_model} / ${experiment.candidate_model}`;
    const meta = document.createElement("p");
    meta.className = "meta";
    meta.textContent =
      `${new Date(experiment.created_at).toLocaleString("fr-FR")} · ${experiment.cases.length} cas · ${decisionLabels[experiment.decision]}`;
    card.append(heading, meta);
    const ratingCounts = {
      baseline: experiment.cases.filter((item) => item.rating === "baseline").length,
      candidate: experiment.cases.filter((item) => item.rating === "candidate").length,
      tie: experiment.cases.filter((item) => item.rating === "tie").length,
    };
    const unratedCount = experiment.cases.length
      - ratingCounts.baseline
      - ratingCounts.candidate
      - ratingCounts.tie;
    const aggregate = document.createElement("p");
    aggregate.className = "meta";
    aggregate.textContent =
      `Avis par cas · Référence ${ratingCounts.baseline} · Candidat ${ratingCounts.candidate} · Égalité ${ratingCounts.tie} · À noter ${unratedCount}`;
    card.append(aggregate);

    for (const item of experiment.cases) {
      const caseCard = document.createElement("section");
      caseCard.className = "experiment-case";
      const caseTitle = document.createElement("h4");
      caseTitle.textContent = `Cas ${item.case_order}`;
      const prompt = document.createElement("details");
      const promptSummary = document.createElement("summary");
      promptSummary.textContent = "Prompt utilisé";
      const promptText = document.createElement("pre");
      promptText.textContent = item.prompt;
      prompt.append(promptSummary, promptText);
      caseCard.append(caseTitle, prompt);

      for (const [label, model, response] of [
        ["Référence", experiment.baseline_model, item.baseline_response],
        ["Candidat", experiment.candidate_model, item.candidate_response],
      ]) {
        const title = document.createElement("p");
        title.className = "meta";
        title.textContent = `${label} · ${model}`;
        const output = document.createElement("pre");
        output.textContent = response;
        caseCard.append(title, output);
      }
      if (experiment.decision === "pending") {
        const ratings = document.createElement("div");
        ratings.className = "experiment-actions";
        for (const [rating, label] of Object.entries(caseRatingLabels)) {
          const button = document.createElement("button");
          button.type = "button";
          button.textContent = label;
          button.classList.toggle("selected", item.rating === rating);
          button.addEventListener("click", async () => {
            ratings.querySelectorAll("button").forEach((choice) => {
              choice.disabled = true;
            });
            try {
              await api(
                `/api/model-experiments/${experiment.id}/cases/${item.case_order}/rating`,
                {
                  method: "POST",
                  body: JSON.stringify({ rating }),
                },
              );
              await loadModelExperiments();
              showNotice(`Avis enregistré pour le cas ${item.case_order}.`);
            } catch (error) {
              ratings.querySelectorAll("button").forEach((choice) => {
                choice.disabled = false;
              });
              showNotice(error.message, true);
            }
          });
          ratings.append(button);
        }
        caseCard.append(ratings);
      } else {
        const rating = document.createElement("p");
        rating.className = "meta";
        rating.textContent = `Avis : ${caseRatingLabels[item.rating] || "non renseigné"}`;
        caseCard.append(rating);
      }
      card.append(caseCard);
    }

    if (experiment.decision === "pending") {
      if (unratedCount) {
        const guidance = document.createElement("p");
        guidance.className = "meta";
        guidance.textContent =
          "Note chaque cas pour activer le choix de la référence ou du candidat.";
        card.append(guidance);
      }
      const actions = document.createElement("div");
      actions.className = "experiment-actions";
      for (const [decision, label] of [
        ["baseline", "Garder la référence"],
        ["candidate", "Adopter le candidat"],
        ["inconclusive", "Non concluant"],
      ]) {
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = label;
        button.disabled = decision !== "inconclusive" && unratedCount > 0;
        button.addEventListener("click", async () => {
          button.disabled = true;
          try {
            await api(`/api/model-experiments/${experiment.id}/decision`, {
              method: "POST",
              body: JSON.stringify({ decision }),
            });
            await loadStatus();
            await loadModelExperiments();
            showNotice(
              decision === "candidate"
                ? `Le candidat est maintenant sélectionné pour le mode ${mode ? mode.label : experiment.mode}.`
                : "Décision enregistrée. Le routage n'a pas été modifié.",
            );
          } catch (error) {
            button.disabled = false;
            showNotice(error.message, true);
          }
        });
        actions.append(button);
      }
      card.append(actions);
    }
    list.append(card);
  }
}

async function loadModelExperiments() {
  if (!latestStatus) latestStatus = await api("/api/status");
  const modeSelect = $("#experiment-mode");
  const selectedMode = modeSelect.value || latestStatus.mode;
  modeSelect.replaceChildren();
  for (const mode of latestStatus.modes) {
    const option = document.createElement("option");
    option.value = mode.id;
    option.textContent = mode.label;
    option.selected = mode.id === selectedMode;
    modeSelect.append(option);
  }
  populateExperimentCandidates();
  const { experiments } = await api("/api/model-experiments");
  renderModelExperiments(experiments);
}

async function searchWorkspace() {
  const query = $("#workspace-query").value.trim();
  const path = $("#workspace-path").value.trim() || ".";
  const result = await api(
    `/api/tools/search?q=${encodeURIComponent(query)}&path=${encodeURIComponent(path)}`,
  );
  renderWorkspaceEntries(result.matches, true);
}

async function loadPortableModels() {
  try {
    const result = await api("/api/portable-models");
    const portable = result.portable;
    const label = $("#portable-models-label");
    if (!portable.manifest_present) {
      label.textContent =
        portable.manifest_error || "Manifest des modèles portables absent.";
      return;
    }
    const ollamaReady = portable.ollama_directory_present;
    const whisperReady = portable.whisper_directory_present;
    const ollamaBytes = Number(portable.ollama_bytes || 0);
    const ollamaSize = ollamaBytes
      ? `${Math.round(ollamaBytes / (1024 ** 3))} Go`
      : "0 Go";
    const whisperBytes = Number(portable.whisper_bytes || 0);
    const whisperSize = whisperBytes
      ? `${Math.round(whisperBytes / (1024 ** 2))} Mo`
      : "0 Mo";
    label.textContent =
      `Modèles portables · Ollama ${ollamaReady ? ollamaSize : "vide"} · `
      + `Whisper ${whisperReady ? whisperSize : "vide"}`;
  } catch (error) {
    $("#portable-models-label").textContent =
      "Statut des modèles portables indisponible.";
  }
}

async function setInterface(interfaceName, persist = true) {
  const interfaceId = interfaceName === "1" ? "1" : "2";
  document.body.classList.toggle("interface-one", interfaceId === "1");
  document.body.classList.toggle("interface-two-active", interfaceId === "2");
  const interfaceTwo = $("#interface-two");
  if (interfaceId === "1") {
    interfaceTwo.hidden = true;
  } else {
    interfaceTwo.hidden = false;
  }
  if (persist) {
    try {
      await api("/api/interface", {
        method: "POST",
        body: JSON.stringify({ interface: interfaceId }),
      });
    } catch (error) {
      showNotice(error.message, true);
    }
  }
  if (interfaceId === "2") {
    $("#interface-two-input").focus();
  } else {
    const activeTab = document.querySelector(".tab.active");
    if (activeTab) activeTab.focus();
  }
}

async function submitInterfaceTwoMessage(message) {
  const trimmed = message.trim();
  if (!trimmed) return;
  const input = $("#interface-two-input");
  const orb = $("#jarvis-orb");
  const status = $("#interface-two-status");
  const answer = $("#interface-two-answer");
  input.value = "";
  input.disabled = true;
  orb.classList.add("thinking");
  status.textContent = "Réflexion en cours";
  answer.textContent = "";
  try {
    const result = await api("/api/chat", {
      method: "POST",
      body: JSON.stringify({
        message: trimmed,
        conversation_id: activeConversationId,
        web_search: "auto",
      }),
    });
    answer.textContent = result.answer;
    status.textContent = result.interface_changed
      ? "Interface mise à jour"
      : "Réponse reçue";
    speakArgosAnswer(result.answer);
    if (result.interface_changed) {
      await setInterface(result.interface_changed, false);
    }
  } catch (error) {
    status.textContent = "Demande impossible";
    answer.textContent = error.message;
  } finally {
    orb.classList.remove("thinking");
    input.disabled = false;
  }
}

async function loadStatus() {
  const status = await api("/api/status");
  latestStatus = status;
  const modeSelect = $("#mode-select");
  modeSelect.replaceChildren();
  for (const mode of status.modes) {
    const option = document.createElement("option");
    option.value = mode.id;
    option.textContent = mode.label;
    option.selected = mode.id === status.mode;
    modeSelect.append(option);
  }
  const modelSelect = $("#model-select");
  modelSelect.replaceChildren();
  const modelPreference = status.mode_model_preferences[status.mode];
  const fallbackOption = document.createElement("option");
  fallbackOption.value = "fallback";
  fallbackOption.textContent = `Modèle global (${status.fallback_model || status.selected_model})`;
  fallbackOption.selected = modelPreference === "fallback";
  modelSelect.append(fallbackOption);
  const recommendedModel = status.recommended_models[status.mode];
  const recommendedOption = document.createElement("option");
  recommendedOption.value = "recommended";
  recommendedOption.textContent = recommendedModel
    ? `Automatique · ${recommendedModel}${status.models.includes(recommendedModel) ? "" : " (pas installé — global utilisé)"}`
    : `Automatique · modèle global (${status.fallback_model || status.selected_model})`;
  recommendedOption.selected = modelPreference === "recommended";
  modelSelect.append(recommendedOption);
  const models = status.models.length ? status.models : [status.selected_model];
  for (const name of models) {
    const option = document.createElement("option");
    option.value = name;
    option.textContent = name;
    option.selected = modelPreference === name;
    modelSelect.append(option);
  }
  const feedback = status.feedback_stats.find(
    (item) => item.mode === status.mode && item.model === status.selected_model_for_mode,
  );
  $("#feedback-summary").textContent = feedback
    ? `Avis ${status.mode} · ${status.selected_model_for_mode} : ${feedback.positive}/${feedback.total} utiles`
    : "Aucun avis enregistré pour ce mode et modèle.";
  $("#status-dot").classList.toggle("online", status.ollama_connected);
  $("#connection-label").textContent = status.ollama_connected
    ? status.models.length
      ? `Ollama connecté · ${status.models.length} modèle(s)`
      : "Ollama connecté · aucun modèle"
    : "Ollama déconnecté";
  if (!status.ollama_connected || status.model_error) {
    showNotice(`${status.model_error || ""} Installe Ollama et télécharge un modèle (par exemple : ollama pull qwen2.5).`, true);
  }
  if ($("#panel-experiments").classList.contains("active")) {
    populateExperimentCandidates();
  }
}

async function loadLocalImages() {
  const select = $("#chat-image-select");
  if (!select) return;
  try {
    const result = await api("/api/tools/images");
    select.replaceChildren();
    const none = document.createElement("option");
    none.value = "";
    none.textContent = "Aucune image";
    select.append(none);
    for (const image of result.images) {
      const option = document.createElement("option");
      option.value = image.path;
      option.textContent = `${image.path} (${Math.ceil(image.size / 1024)} Ko)`;
      select.append(option);
    }
  } catch (error) {
    showNotice(error.message, true);
  }
}

const screenCaptureButton = $("#screen-capture-button");
const clearScreenCaptureButton = $("#clear-screen-capture-button");
const screenCaptureStatus = $("#screen-capture-status");
const screenCapturePreview = $("#screen-capture-preview");
const localImageSelect = $("#chat-image-select");

function clearScreenCapture() {
  if (capturedScreen) URL.revokeObjectURL(capturedScreen.previewUrl);
  capturedScreen = null;
  screenCapturePreview.removeAttribute("src");
  screenCapturePreview.classList.add("hidden");
  clearScreenCaptureButton.hidden = true;
  screenCaptureStatus.textContent = "Capture retirée.";
}

clearScreenCaptureButton.addEventListener("click", clearScreenCapture);
localImageSelect.addEventListener("change", () => {
  if (localImageSelect.value && capturedScreen) clearScreenCapture();
});

screenCaptureButton.addEventListener("click", async () => {
  if (
    !navigator.mediaDevices
    || typeof navigator.mediaDevices.getDisplayMedia !== "function"
  ) {
    screenCaptureStatus.textContent =
      "La capture d’écran n’est pas prise en charge par ce navigateur.";
    return;
  }

  screenCaptureButton.disabled = true;
  screenCaptureStatus.textContent =
    "Choisis l’écran ou la fenêtre à partager dans le navigateur.";
  let stream = null;
  let video = null;
  try {
    stream = await navigator.mediaDevices.getDisplayMedia({
      video: true,
      audio: false,
    });
    video = document.createElement("video");
    video.muted = true;
    video.playsInline = true;
    video.srcObject = stream;
    const metadataReady = new Promise((resolve, reject) => {
      video.addEventListener("loadedmetadata", resolve, { once: true });
      video.addEventListener(
        "error",
        () => reject(new Error("Le flux vidéo ne peut pas être lu.")),
        { once: true },
      );
    });
    await video.play();
    await metadataReady;
    await new Promise((resolve) => requestAnimationFrame(resolve));
    if (!video.videoWidth || !video.videoHeight) {
      throw new Error("Le navigateur n’a fourni aucune image.");
    }

    const scale = Math.min(
      1,
      1920 / video.videoWidth,
      1920 / video.videoHeight,
    );
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(video.videoWidth * scale));
    canvas.height = Math.max(1, Math.round(video.videoHeight * scale));
    const context = canvas.getContext("2d");
    if (!context) throw new Error("Impossible de préparer l’image.");
    context.drawImage(video, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise((resolve, reject) => {
      canvas.toBlob(
        (value) => value
          ? resolve(value)
          : reject(new Error("Impossible de compresser la capture.")),
        "image/jpeg",
        0.82,
      );
    });
    const dataUrl = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.addEventListener("load", () => {
        if (typeof reader.result === "string") resolve(reader.result);
        else reject(new Error("Impossible de lire la capture."));
      }, { once: true });
      reader.addEventListener(
        "error",
        () => reject(reader.error || new Error("Impossible de lire la capture.")),
        { once: true },
      );
      reader.readAsDataURL(blob);
    });
    const prefix = "data:image/jpeg;base64,";
    if (!dataUrl.startsWith(prefix)) {
      throw new Error("Le format de capture produit par le navigateur est invalide.");
    }

    clearScreenCapture();
    localImageSelect.value = "";
    capturedScreen = {
      base64: dataUrl.slice(prefix.length),
      mime: "image/jpeg",
      previewUrl: URL.createObjectURL(blob),
    };
    screenCapturePreview.src = capturedScreen.previewUrl;
    screenCapturePreview.classList.remove("hidden");
    clearScreenCaptureButton.hidden = false;
    screenCaptureStatus.textContent =
      "Capture prête. Elle sera envoyée au modèle avec ton prochain message, sans être conservée.";
  } catch (error) {
    screenCaptureStatus.textContent = error.name === "NotAllowedError"
      ? "Capture annulée ou autorisation refusée."
      : `Capture impossible (${error.message || error.name}).`;
  } finally {
    if (video) video.srcObject = null;
    if (stream) stream.getTracks().forEach((track) => track.stop());
    screenCaptureButton.disabled = false;
  }
});

const speechStatus = $("#voice-status");
const voiceInputButton = $("#voice-input-button");
const audioFileInput = $("#audio-file-input");
const transcribeAudioButton = $("#transcribe-audio-button");
const audioTranscriptPanel = $("#audio-transcript-panel");
const audioTranscript = $("#audio-transcript");
const audioTranscriptActions = $("#audio-transcript-actions");
const voiceOutputToggle = $("#voice-output-toggle");
const voiceOutputStatus = $("#voice-output-status");
const MAX_AUDIO_BYTES = 20 * 1024 * 1024;
const MAX_AUDIO_SECONDS = 180;
let audioRecorder = null;
let audioStream = null;
let audioChunks = [];
let audioRecordingTimer = null;

function setAudioTranscript(text) {
  audioTranscript.value = text;
  audioTranscriptPanel.hidden = !text;
  audioTranscriptActions.hidden = !text;
  if (
    text
    && document.body.classList.contains("interface-two-active")
    && window.interfaceTwoVoiceRequested
  ) {
    window.interfaceTwoVoiceRequested = false;
    $("#interface-two-mic").setAttribute("aria-pressed", "false");
    $("#jarvis-orb").classList.remove("listening");
    submitInterfaceTwoMessage(text);
  }
}

async function transcribeAudio(blob) {
  setAudioTranscript("");
  if (!blob.size) {
    speechStatus.textContent = "L’enregistrement audio est vide.";
    return;
  }
  if (blob.size > MAX_AUDIO_BYTES) {
    speechStatus.textContent = "L’audio dépasse la limite de 20 Mo.";
    return;
  }
  voiceInputButton.disabled = true;
  transcribeAudioButton.disabled = true;
  audioFileInput.disabled = true;
  speechStatus.textContent = "Transcription locale en cours. Le premier lancement télécharge le modèle Whisper.";
  try {
    const response = await fetch("/api/audio/transcribe", {
      method: "POST",
      headers: { "Content-Type": blob.type || "audio/webm" },
      body: blob,
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || `Erreur ${response.status}`);
    setAudioTranscript(payload.text);
    speechStatus.textContent =
      `Transcription locale terminée (${payload.language}, ${payload.duration_seconds} s). Vérifie le texte; l’audio a été traité en mémoire.`;
  } catch (error) {
    speechStatus.textContent =
      `Transcription impossible (${error.message || error.name}).`;
  } finally {
    voiceInputButton.disabled = false;
    audioFileInput.disabled = false;
    transcribeAudioButton.disabled = !audioFileInput.files.length;
  }
}

audioFileInput.addEventListener("change", () => {
  setAudioTranscript("");
  const file = audioFileInput.files[0];
  transcribeAudioButton.disabled = !file;
  speechStatus.textContent = file
    ? `${file.name} est prêt. L’audio sera traité localement après clic sur « Transcrire ».`
    : "La transcription est locale. L’audio n’est jamais envoyé à Ollama ni conservé par ARGOS.";
});

transcribeAudioButton.addEventListener("click", () => {
  const file = audioFileInput.files[0];
  if (file) transcribeAudio(file);
});

voiceInputButton.addEventListener("click", async () => {
  if (audioRecorder && audioRecorder.state !== "inactive") {
    audioRecorder.stop();
    voiceInputButton.textContent = "Enregistrer";
    speechStatus.textContent = "Enregistrement arrêté; transcription locale en cours.";
    $("#interface-two-mic").setAttribute("aria-pressed", "false");
    $("#interface-two-status").textContent = "Transcription locale";
    $("#jarvis-orb").classList.remove("listening");
    return;
  }
  if (!navigator.mediaDevices || typeof navigator.mediaDevices.getUserMedia !== "function"
      || typeof window.MediaRecorder !== "function") {
    speechStatus.textContent = "L’enregistrement microphone n’est pas pris en charge par ce navigateur.";
    return;
  }
  try {
    audioStream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const mimeType = [
      "audio/webm;codecs=opus",
      "audio/ogg;codecs=opus",
      "audio/mp4",
    ].find((candidate) => MediaRecorder.isTypeSupported(candidate));
    audioRecorder = mimeType
      ? new MediaRecorder(audioStream, { mimeType })
      : new MediaRecorder(audioStream);
    audioChunks = [];
    audioRecorder.addEventListener("dataavailable", (event) => {
      if (event.data.size) audioChunks.push(event.data);
    });
    audioRecorder.addEventListener("error", (event) => {
      speechStatus.textContent =
        `Enregistrement audio impossible (${event.error?.message || "erreur inconnue"}).`;
        if (audioRecorder && audioRecorder.state !== "inactive") audioRecorder.stop();
    });
    audioRecorder.addEventListener("stop", () => {
      clearTimeout(audioRecordingTimer);
      if (audioStream) audioStream.getTracks().forEach((track) => track.stop());
      audioStream = null;
      voiceInputButton.textContent = "Enregistrer";
      const recording = new Blob(audioChunks, {
        type: audioRecorder.mimeType || "audio/webm",
      });
      audioRecorder = null;
      audioChunks = [];
      transcribeAudio(recording);
    }, { once: true });
    audioRecorder.start();
    audioFileInput.disabled = true;
    transcribeAudioButton.disabled = true;
    voiceInputButton.textContent = "Arrêter";
    speechStatus.textContent = "Enregistrement actif. L’audio reste dans le navigateur jusqu’à l’arrêt.";
    audioRecordingTimer = setTimeout(() => {
      if (audioRecorder && audioRecorder.state !== "inactive") {
        audioRecorder.stop();
        speechStatus.textContent = "Limite de 3 minutes atteinte; transcription locale en cours.";
      }
    }, MAX_AUDIO_SECONDS * 1000);
  } catch (error) {
    if (audioStream) audioStream.getTracks().forEach((track) => track.stop());
    audioStream = null;
    speechStatus.textContent =
      error.name === "NotAllowedError"
        ? "Accès au microphone refusé."
        : `Impossible de démarrer l’enregistrement (${error.message || error.name}).`;
  }
});

$("#insert-audio-transcript").addEventListener("click", () => {
  const transcript = audioTranscript.value.trim();
  if (!transcript) return;
  const combined = chatInput.value.trim()
    ? `${chatInput.value.trim()}\n\n${transcript}`
    : transcript;
  if (combined.length > chatInput.maxLength) {
    speechStatus.textContent = "La transcription et le message dépasseraient la limite du champ.";
    return;
  }
  chatInput.value = combined;
  chatInput.dispatchEvent(new Event("input"));
  chatInput.focus();
  speechStatus.textContent = "Transcription ajoutée au message; elle ne sera envoyée qu’après ton clic sur Envoyer.";
});

$("#prepare-audio-analysis").addEventListener("click", () => {
  const transcript = audioTranscript.value.trim();
  if (!transcript) return;
  if (localImageSelect.value || capturedScreen) {
    speechStatus.textContent = "Retire l’image ou la capture d’écran avant de préparer l’analyse audio.";
    return;
  }
  const prompt = `Analyse cette transcription audio. Résume les informations importantes et réponds aux questions exprimées. Signale les passages incertains.\n\nTranscription :\n${transcript}`;
  const composed = chatInput.value.trim()
    ? `${chatInput.value.trim()}\n\n${prompt}`
    : prompt;
  if (composed.length > chatInput.maxLength) {
    speechStatus.textContent = "La transcription est trop longue pour être envoyée au modèle.";
    return;
  }
  const webSearchWasEnabled = webSearchToggle.checked;
  webSearchToggle.checked = false;
  chatInput.value = composed;
  chatInput.dispatchEvent(new Event("input"));
  chatInput.focus();
  speechStatus.textContent = webSearchWasEnabled
    ? "Recherche Web désactivée. L’analyse préparée n’enverra que le texte à Ollama après ton clic sur Envoyer."
    : "Analyse préparée. Seul le texte sera envoyé à Ollama après ton clic sur Envoyer.";
});

if (!navigator.mediaDevices || typeof navigator.mediaDevices.getUserMedia !== "function"
    || typeof window.MediaRecorder !== "function") {
  voiceInputButton.disabled = true;
  speechStatus.textContent = "Enregistrement microphone non pris en charge par ce navigateur; tu peux choisir un fichier audio.";
}

const supportsSpeechSynthesis =
  typeof window.SpeechSynthesisUtterance === "function"
  && window.speechSynthesis
  && typeof window.speechSynthesis.speak === "function";
if (!supportsSpeechSynthesis) {
  voiceOutputToggle.disabled = true;
  voiceOutputStatus.textContent =
    "Lecture vocale non prise en charge par ce navigateur.";
}
function cancelAssistantSpeech() {
  try {
    window.speechSynthesis.cancel();
    return true;
  } catch (error) {
    voiceOutputStatus.textContent =
      `Impossible d'arrêter la lecture vocale (${error.message || error.name}).`;
    return false;
  }
}
voiceOutputToggle.addEventListener("change", () => {
  if (!voiceOutputToggle.checked && supportsSpeechSynthesis) {
    cancelAssistantSpeech();
  }
});

function speakAssistantAnswer(answer) {
  if (!voiceOutputToggle.checked || !supportsSpeechSynthesis) return;
  try {
    if (!cancelAssistantSpeech()) return;
    const utterance = new window.SpeechSynthesisUtterance(answer);
    utterance.lang = "fr-FR";
    utterance.rate = 1;
    utterance.onerror = (event) => {
      voiceOutputStatus.textContent =
        `Lecture vocale indisponible (${event.error || "erreur inconnue"}).`;
    };
    window.speechSynthesis.speak(utterance);
    voiceOutputStatus.textContent = "";
  } catch (error) {
    voiceOutputStatus.textContent =
      `Impossible de lire la réponse à voix haute (${error.message || error.name}).`;
  }
}

let interfaceTwoVoiceEnabled =
  localStorage.getItem("argos.interface2.voice") !== "off";

function chooseArgosVoice() {
  if (!supportsSpeechSynthesis) return null;
  const voices = window.speechSynthesis.getVoices();
  if (!voices.length) return null;
  const normalized = (voice) =>
    `${voice.name || ""} ${voice.lang || ""}`.toLocaleLowerCase();
  const preferredNames = [
    "claude",
    "thomas",
    "paul",
    "antoine",
    "julie",
    "henri",
    "david",
    "mark",
  ];
  for (const name of preferredNames) {
    const voice = voices.find((item) =>
      normalized(item).includes(name)
      && /^fr/i.test(item.lang || "")
    );
    if (voice) return voice;
  }
  const frenchMale = voices.find((item) =>
    /^fr/i.test(item.lang || "")
    && /(male|homme|thomas|paul|antoine|henri|david|mark)/i.test(
      normalized(item),
    )
  );
  if (frenchMale) return frenchMale;
  const french = voices.find((item) => /^fr/i.test(item.lang || ""));
  if (french) return french;
  return voices.find((item) => /^en/i.test(item.lang || "")) || voices[0];
}

function speakArgosAnswer(answer) {
  if (!interfaceTwoVoiceEnabled || !supportsSpeechSynthesis) return;
  if (!answer || typeof answer !== "string") return;
  try {
    window.speechSynthesis.cancel();
    const utterance = new window.SpeechSynthesisUtterance(answer);
    const voice = chooseArgosVoice();
    if (voice) utterance.voice = voice;
    utterance.lang = voice?.lang || "fr-FR";
    utterance.rate = 0.86;
    utterance.pitch = 0.78;
    utterance.volume = 0.92;
    utterance.onstart = () => {
      $("#interface-two-status").textContent = "ARGOS parle";
      $("#jarvis-orb").classList.add("speaking");
    };
    utterance.onend = () => {
      $("#interface-two-status").textContent = "À votre écoute";
      $("#jarvis-orb").classList.remove("speaking");
    };
    utterance.onerror = (event) => {
      $("#interface-two-status").textContent =
        event.error === "canceled"
          ? "Voix arrêtée"
          : "Voix indisponible";
      $("#jarvis-orb").classList.remove("speaking");
    };
    window.speechSynthesis.speak(utterance);
  } catch {
    $("#interface-two-status").textContent = "Voix indisponible";
  }
}

chatForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const message = chatInput.value.trim();
  if (!message) return;
  const webSearch = webSearchToggle.checked ? "auto" : false;
  const workspaceSearch = workspaceSearchToggle.checked;
  const imagePath = localImageSelect.value;
  const screenImage = capturedScreen;
  let requestSucceeded = false;
  sendButton.disabled = true;
  chatInput.disabled = true;
  webSearchToggle.disabled = true;
  workspaceSearchToggle.disabled = true;
  localImageSelect.disabled = true;
  screenCaptureButton.disabled = true;
  clearScreenCaptureButton.disabled = true;
  appNotice.classList.add("hidden");
  const optimistic = [...chatMessages.querySelectorAll(".message")].map((row) => ({
    role: row.classList.contains("user") ? "user" : "assistant",
    content: row.querySelector(".message-body > div:last-child").textContent,
  }));
  renderMessages([...optimistic, { role: "user", content: message }]);
  chatInput.value = "";
  try {
    const result = await api("/api/chat", {
      method: "POST",
      body: JSON.stringify({
        message,
        conversation_id: activeConversationId,
        web_search: webSearch,
        workspace_search: workspaceSearch,
        image_path: imagePath || null,
        image_base64: screenImage ? screenImage.base64 : null,
        image_mime: screenImage ? screenImage.mime : null,
      }),
    });
    requestSucceeded = true;
    renderMessages(result.messages);
    if (result.mode_changed) await loadStatus();
    speakAssistantAnswer(result.answer);
    conversations = (await api("/api/conversations")).conversations;
    renderConversations();
    if (result.remembered.length) {
      showNotice(`Mémoire mise à jour : ${result.remembered.join(", ")}. Tu peux la consulter ou la supprimer dans l’onglet Mémoire.`);
    }
  } catch (error) {
    renderMessages(optimistic);
    chatInput.value = message;
    showNotice(error.message, true);
  } finally {
    sendButton.disabled = false;
    chatInput.disabled = false;
    webSearchToggle.checked = true;
    webSearchToggle.disabled = false;
    workspaceSearchToggle.checked = false;
    workspaceSearchToggle.disabled = false;
    localImageSelect.disabled = false;
    localImageSelect.value = "";
    screenCaptureButton.disabled = false;
    clearScreenCaptureButton.disabled = false;
    if (requestSucceeded && capturedScreen === screenImage) {
      clearScreenCapture();
    }
    chatInput.focus();
  }
});

chatInput.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    chatForm.requestSubmit();
  }
});

$("#mode-select").addEventListener("change", async (event) => {
  try {
    await api("/api/mode", { method: "POST", body: JSON.stringify({ mode: event.target.value }) });
    await loadStatus();
  } catch (error) { showNotice(error.message, true); }
});

$("#model-select").addEventListener("change", async (event) => {
  try {
    await api("/api/model", {
      method: "POST",
      body: JSON.stringify({
        model: event.target.value,
        mode: $("#mode-select").value,
      }),
    });
    await loadStatus();
  } catch (error) { showNotice(error.message, true); }
});

$("#memory-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const formElement = event.currentTarget;
  const form = new FormData(formElement);
  try {
    await api("/api/memories", {
      method: "POST",
      body: JSON.stringify({ key: form.get("key"), value: form.get("value") }),
    });
    formElement.reset();
    await loadMemories();
  } catch (error) { showNotice(error.message, true); }
});

$("#knowledge-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const formElement = event.currentTarget;
  const form = new FormData(formElement);
  try {
    await api("/api/knowledge", {
      method: "POST",
      body: JSON.stringify({
        title: form.get("title"),
        content: form.get("content"),
        tags: form.get("tags"),
      }),
    });
    formElement.reset();
    await loadKnowledge($("#knowledge-search").value);
  } catch (error) { showNotice(error.message, true); }
});

$("#knowledge-search").addEventListener("input", (event) => {
  loadKnowledge(event.target.value).catch((error) => showNotice(error.message, true));
});

$("#procedure-search").addEventListener("input", (event) => {
  loadProcedures(event.target.value).catch((error) => showNotice(error.message, true));
});

const softwareWorkflowForm = $("#software-workflow-form");
const softwareAppSelect = $("#software-app");
const softwareWindowSelect = $("#software-window");
const softwareWorkflowStatus = $("#software-workflow-status");
const softwareActionPreview = $("#software-action-preview");
const softwareActionApprove = $("#software-action-approve");
const softwareActionReject = $("#software-action-reject");
let pendingSoftwareAction = null;
let recordedSoftwareSteps = [];
let replaySoftwareContext = null;
let recordedSoftwareApp = null;
let lastSoftwareVerification = null;

async function loadSoftwareWindows() {
  const refreshButton = $("#software-window-refresh");
  refreshButton.disabled = true;
  softwareWindowSelect.disabled = true;
  softwareWindowSelect.replaceChildren();
  softwareWorkflowStatus.textContent = "Recherche des fenêtres ouvertes…";
  try {
    const app = softwareAppSelect.value;
    const result = await api(`/api/software/windows?app=${encodeURIComponent(app)}`);
    if (!result.windows.length) {
      const option = document.createElement("option");
      option.value = "";
      option.textContent = "Aucune fenêtre compatible trouvée";
      softwareWindowSelect.append(option);
      softwareWorkflowStatus.textContent =
        "Ouvre l’application choisie puis recherche ses fenêtres.";
      return;
    }
    for (const window of result.windows) {
      const option = document.createElement("option");
      option.value = String(window.id);
      option.textContent = `${window.title} (${window.width} × ${window.height})`;
      softwareWindowSelect.append(option);
    }
    softwareWindowSelect.disabled = false;
    softwareWorkflowStatus.textContent =
      "Choisis une fenêtre et décris la prochaine étape à effectuer.";
  } catch (error) {
    softwareWorkflowStatus.textContent = error.message;
  } finally {
    refreshButton.disabled = false;
  }
}

function describeSoftwareAction(action) {
  if (action.kind === "click") {
    return `Clic gauche dans la fenêtre aux coordonnées (${action.x}, ${action.y}).`;
  }
  if (action.kind === "type_text") {
    return `Saisir exactement ce texte :\n${action.text}`;
  }
  return `Appuyer sur la touche « ${action.key} ».`;
}

function clearSoftwareAction() {
  pendingSoftwareAction = null;
  lastSoftwareVerification = null;
  softwareActionPreview.classList.add("hidden");
  $("#software-verification").classList.add("hidden");
  $("#software-verification-note").value = "";
  $("#software-preview-image").removeAttribute("src");
}

function renderRecordedSoftwareSteps() {
  const list = $("#software-recorded-steps");
  list.replaceChildren();
  if (!recordedSoftwareSteps.length) {
    const item = document.createElement("li");
    item.className = "meta";
    item.textContent = "Aucune étape enregistrée dans cette session.";
    list.append(item);
  } else {
    recordedSoftwareSteps.forEach((step, index) => {
      const item = document.createElement("li");
      item.textContent = `${index + 1}. ${step.instruction} — ${describeSoftwareAction(step.action)}`;
      list.append(item);
    });
  }
  $("#software-save-workflow").disabled =
    recordedSoftwareSteps.length === 0
    || !$("#software-workflow-title").value.trim();
}

async function loadSoftwareWorkflows() {
  const list = $("#software-workflow-list");
  list.replaceChildren();
  try {
    const result = await api("/api/software/workflows");
    if (!result.workflows.length) {
      const empty = document.createElement("p");
      empty.className = "meta";
      empty.textContent = "Aucun workflow logiciel enregistré.";
      list.append(empty);
      return;
    }
    for (const workflow of result.workflows) {
      const card = document.createElement("article");
      card.className = "software-workflow-card";
      const title = document.createElement("h4");
      title.textContent = workflow.title;
      const meta = document.createElement("p");
      meta.textContent = `${softwareAppLabel(workflow.app)} · ${workflow.steps.length} étape(s)`;
      card.append(title, meta);
      if (workflow.description) {
        const description = document.createElement("p");
        description.textContent = workflow.description;
        card.append(description);
      }
      const steps = document.createElement("ol");
      for (const step of workflow.steps) {
        const item = document.createElement("li");
        item.textContent =
          `${step.instruction} — ${describeSoftwareAction(step.action)}`;
        steps.append(item);
      }
      card.append(steps);
      const buttons = document.createElement("div");
      buttons.className = "software-workflow-card-buttons";
      const replay = document.createElement("button");
      replay.type = "button";
      replay.className = "primary-button";
      replay.textContent = "Préparer la première étape";
      replay.addEventListener("click", () => {
        softwareAppSelect.value = workflow.app;
        $("#software-goal").value = workflow.goal;
        $("#software-instruction").value = workflow.steps[0].instruction;
        replaySoftwareContext = {
          workflowId: workflow.id,
          stepOrder: 1,
          stepCount: workflow.steps.length,
        };
        loadSoftwareWindows();
        softwareWorkflowStatus.textContent =
          "Workflow chargé. Choisis une fenêtre compatible, puis prépare sa première étape.";
      });
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "action-button";
      remove.textContent = "Supprimer";
      remove.addEventListener("click", async () => {
        if (!window.confirm(`Supprimer le workflow « ${workflow.title} » ?`)) return;
        try {
          await api(`/api/software/workflows/${workflow.id}`, { method: "DELETE" });
          await loadSoftwareWorkflows();
          showNotice("Workflow logiciel supprimé.");
        } catch (error) { showNotice(error.message, true); }
      });
      buttons.append(replay, remove);
      card.append(buttons);
      list.append(card);
    }
  } catch (error) {
    showNotice(error.message, true);
  }
}

function softwareAppLabel(app) {
  const labels = {
    vscode: "VS Code",
    blender: "Blender",
    unreal_engine: "Unreal Engine",
    godot: "Godot",
  };
  return labels[app] || app;
}

$("#software-workflow-title").addEventListener("input", renderRecordedSoftwareSteps);
$("#software-clear-recording").addEventListener("click", () => {
  recordedSoftwareSteps = [];
  recordedSoftwareApp = null;
  recordedSoftwareApp = null;
  renderRecordedSoftwareSteps();
  softwareWorkflowStatus.textContent = "Séquence d’enregistrement effacée.";
});
$("#software-save-workflow").addEventListener("click", async () => {
  if (!recordedSoftwareSteps.length) return;
  const title = $("#software-workflow-title").value.trim();
  if (!title) return;
  try {
    await api("/api/software/workflows", {
      method: "POST",
      body: JSON.stringify({
        title,
        description: $("#software-workflow-description").value,
        app: recordedSoftwareApp || softwareAppSelect.value,
        goal: $("#software-goal").value,
        steps: recordedSoftwareSteps,
      }),
    });
    recordedSoftwareSteps = [];
    $("#software-workflow-title").value = "";
    $("#software-workflow-description").value = "";
    renderRecordedSoftwareSteps();
    await loadSoftwareWorkflows();
    softwareWorkflowStatus.textContent = "Workflow enregistré localement.";
  } catch (error) {
    softwareWorkflowStatus.textContent = error.message;
  }
});

$("#software-window-refresh").addEventListener("click", loadSoftwareWindows);
softwareAppSelect.addEventListener("change", () => {
  clearSoftwareAction();
  replaySoftwareContext = null;
  loadSoftwareWindows();
});

softwareWorkflowForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (pendingSoftwareAction) {
    softwareWorkflowStatus.textContent =
      "Confirme ou refuse l’action affichée avant d’en proposer une autre.";
    return;
  }
  const button = $("#software-propose-button");
  button.disabled = true;
  softwareActionPreview.classList.add("hidden");
  softwareWorkflowStatus.textContent =
    "Capture de la fenêtre et préparation d’une seule action…";
  try {
    const proposal = replaySoftwareContext
      ? await api(
          `/api/software/workflows/${replaySoftwareContext.workflowId}/propose`,
          {
            method: "POST",
            body: JSON.stringify({
              step_order: replaySoftwareContext.stepOrder,
              window_id: Number(softwareWindowSelect.value),
            }),
          },
        )
      : await api("/api/software/propose", {
          method: "POST",
          body: JSON.stringify({
            app: softwareAppSelect.value,
            window_id: Number(softwareWindowSelect.value),
            goal: $("#software-goal").value,
            instruction: $("#software-instruction").value,
          }),
        });
    pendingSoftwareAction = proposal;
    $("#software-window-title").textContent =
      `${proposal.app} — ${proposal.window_title}`;
    $("#software-preview-image").src =
      `data:image/jpeg;base64,${proposal.screenshot}`;
    $("#software-action-description").textContent =
      describeSoftwareAction(proposal.action);
    if (proposal.stored_action) {
      $("#software-action-description").textContent =
        `Action enregistrée : ${describeSoftwareAction(proposal.stored_action)}\n` +
        `Action adaptée : ${describeSoftwareAction(proposal.action)}`;
    }
    $("#software-action-warning").textContent = proposal.restored_to_previous
      ? proposal.warning
      : `${proposal.warning} Windows n’a pas restauré automatiquement la fenêtre précédente.`;
    if (proposal.adaptation) {
      $("#software-action-warning").textContent =
        `${proposal.adaptation} ${$("#software-action-warning").textContent}`;
    }
    softwareActionPreview.classList.remove("hidden");
    softwareWorkflowStatus.textContent =
      "Aucune action n’a encore été exécutée. Examine la capture et l’action.";
  } catch (error) {
    softwareWorkflowStatus.textContent = error.message;
  } finally {
    button.disabled = false;
  }
});

async function resolveSoftwareAction(approved) {
  if (!pendingSoftwareAction) return;
  softwareActionApprove.disabled = true;
  softwareActionReject.disabled = true;
  try {
    const result = await api(`/api/software-actions/${encodeURIComponent(pendingSoftwareAction.id)}`, {
      method: "POST",
      body: JSON.stringify({ approved }),
    });
    if (approved) {
      lastSoftwareVerification = {
        result,
        workflowId: pendingSoftwareAction.workflow_id || null,
        stepOrder: pendingSoftwareAction.step_order || replaySoftwareContext?.stepOrder || null,
      };
      if (pendingSoftwareAction.workflow_id) {
        softwareWorkflowStatus.textContent =
          "Action exécutée. Vérifie humainement le résultat avant d'enregistrer la suite.";
      } else {
        if (!recordedSoftwareApp) recordedSoftwareApp = pendingSoftwareAction.app;
        recordedSoftwareSteps.push({
          instruction: $("#software-instruction").value.trim(),
          action: pendingSoftwareAction.action,
          capture_width: pendingSoftwareAction.width,
          capture_height: pendingSoftwareAction.height,
        });
        renderRecordedSoftwareSteps();
        softwareWorkflowStatus.textContent =
          `${result.result.detail} Action ajoutée à la séquence enregistrée.`;
      }
      if (result.result?.after_screenshot) {
        $("#software-preview-image").src =
          `data:image/jpeg;base64,${result.result.after_screenshot}`;
      }
      $("#software-verification-status").textContent =
        result.result?.verification ||
        "Vérification automatique indisponible; le résultat humain est requis.";
      $("#software-verification").classList.remove("hidden");
    } else {
      softwareWorkflowStatus.textContent =
        "Action refusée; rien n’a été envoyé à l’application.";
      clearSoftwareAction();
    }
  } catch (error) {
    softwareWorkflowStatus.textContent =
      `${error.message} Prépare une nouvelle capture avant de continuer.`;
    clearSoftwareAction();
  } finally {
    softwareActionApprove.disabled = false;
    softwareActionReject.disabled = false;
  }
}

softwareActionApprove.addEventListener("click", () => resolveSoftwareAction(true));
softwareActionReject.addEventListener("click", () => resolveSoftwareAction(false));

async function recordSoftwareOutcome(outcome) {
  if (!lastSoftwareVerification) return;
  const note = $("#software-verification-note").value.trim();
  const verification =
    lastSoftwareVerification.result.result?.verification ||
    "Vérification automatique indisponible.";
  if (lastSoftwareVerification.workflowId) {
    try {
      await api(
        `/api/software/workflows/${lastSoftwareVerification.workflowId}/outcome`,
        {
          method: "POST",
          body: JSON.stringify({
            step_order: lastSoftwareVerification.stepOrder,
            outcome,
            note,
            verification,
          }),
        },
      );
      if (outcome === "blocked") {
        replaySoftwareContext = null;
        softwareWorkflowStatus.textContent =
          "Blocage enregistré. Le rejeu s'est arrêté après cette étape.";
        clearSoftwareAction();
        await loadSoftwareWorkflows();
        return;
      }
      if (
        replaySoftwareContext
        && replaySoftwareContext.stepOrder < replaySoftwareContext.stepCount
      ) {
        replaySoftwareContext.stepOrder += 1;
        const workflow = await api("/api/software/workflows");
        const current = workflow.workflows.find(
          (item) => item.id === replaySoftwareContext.workflowId,
        );
        if (current) {
          const nextStep = current.steps.find(
            (item) => item.order === replaySoftwareContext.stepOrder,
          );
          if (nextStep) $("#software-instruction").value = nextStep.instruction;
        }
        softwareWorkflowStatus.textContent =
          `Résultat enregistré. Prépare maintenant l’étape ${replaySoftwareContext.stepOrder}.`;
      } else {
        replaySoftwareContext = null;
        softwareWorkflowStatus.textContent =
          "Workflow terminé. Les résultats de toutes les étapes sont enregistrés.";
      }
      await loadSoftwareWorkflows();
    } catch (error) {
      softwareWorkflowStatus.textContent = error.message;
      return;
    }
  } else {
    softwareWorkflowStatus.textContent =
      outcome === "completed"
        ? "Résultat vérifié. L’action reste dans la séquence."
        : "Blocage vérifié. La séquence reste modifiable avant enregistrement.";
  }
  clearSoftwareAction();
}

$("#software-verification-complete").addEventListener(
  "click",
  () => recordSoftwareOutcome("completed"),
);
$("#software-verification-blocked").addEventListener(
  "click",
  () => recordSoftwareOutcome("blocked"),
);

$("#persona-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const formElement = event.currentTarget;
  const form = new FormData(formElement);
  try {
    await api("/api/persona", {
      method: "POST",
      body: JSON.stringify({
        tone: form.get("tone"),
        detail: form.get("detail"),
      }),
    });
    showNotice("Personnalité mise à jour.");
  } catch (error) { showNotice(error.message, true); }
});

$("#workspace-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    await loadWorkspaceFiles();
  } catch (error) { showNotice(error.message, true); }
});

$("#workspace-search-button").addEventListener("click", () => {
  searchWorkspace().catch((error) => showNotice(error.message, true));
});

const experienceCandidates = $("#experience-candidates");
$("#mission-goal").addEventListener("input", () => {
  experienceCandidates.replaceChildren();
  experienceCandidates.hidden = true;
});

const procedureCandidates = $("#procedure-candidates");
$("#procedure-load-button").addEventListener("click", async () => {
  const button = $("#procedure-load-button");
  button.disabled = true;
  procedureCandidates.replaceChildren();
  procedureCandidates.hidden = false;
  try {
    const result = await api("/api/procedures");
    if (!result.procedures.length) {
      const empty = document.createElement("p");
      empty.textContent = "Aucune procédure enregistrée.";
      procedureCandidates.append(empty);
      return;
    }
    for (const procedure of result.procedures) {
      const label = document.createElement("label");
      label.className = "procedure-candidate";
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.name = "procedure_ids";
      checkbox.value = procedure.id;
      const details = document.createElement("span");
      const title = document.createElement("strong");
      title.textContent = procedure.title;
      const description = document.createElement("span");
      description.textContent = procedure.description || `${procedure.steps.length} étapes`;
      details.append(title, description);
      label.append(checkbox, details);
      procedureCandidates.append(label);
    }
  } catch (error) {
    procedureCandidates.hidden = true;
    showNotice(error.message, true);
  } finally {
    button.disabled = false;
  }
});

$("#experience-search-button").addEventListener("click", async () => {
  const goal = $("#mission-goal").value.trim();
  if (!goal) {
    showNotice("Saisis d’abord un objectif pour chercher des expériences similaires.", true);
    return;
  }
  const searchButton = $("#experience-search-button");
  searchButton.disabled = true;
  experienceCandidates.replaceChildren();
  experienceCandidates.hidden = false;
  try {
    const result = await api(
      `/api/experiences/search?q=${encodeURIComponent(goal)}`,
    );
    if (!result.experiences.length) {
      const empty = document.createElement("p");
      empty.textContent = "Aucun retour d’expérience correspondant.";
      experienceCandidates.append(empty);
      return;
    }
    for (const experience of result.experiences) {
      const label = document.createElement("label");
      label.className = "experience-candidate";
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.name = "experience_ids";
      checkbox.value = experience.id;
      const details = document.createElement("span");
      const source = document.createElement("strong");
      source.textContent = experience.mission_title;
      const content = document.createElement("span");
      content.textContent = experience.content;
      details.append(source, content);
      label.append(checkbox, details);
      experienceCandidates.append(label);
    }
  } catch (error) {
    experienceCandidates.hidden = true;
    showNotice(error.message, true);
  } finally {
    searchButton.disabled = false;
  }
});

$("#mission-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const formElement = event.currentTarget;
  const form = new FormData(formElement);
  const createButton = $("#mission-create-button");
  const experienceIds = [
    ...experienceCandidates.querySelectorAll('input[type="checkbox"]:checked'),
  ].map((input) => Number(input.value));
  const procedureIds = [
    ...procedureCandidates.querySelectorAll('input[type="checkbox"]:checked'),
  ].map((input) => Number(input.value));
  createButton.disabled = true;
  try {
    const result = await api("/api/missions", {
      method: "POST",
      body: JSON.stringify({
        goal: form.get("goal"),
        experience_ids: experienceIds,
        procedure_ids: procedureIds,
      }),
    });
    formElement.reset();
    experienceCandidates.replaceChildren();
    experienceCandidates.hidden = true;
    procedureCandidates.replaceChildren();
    procedureCandidates.hidden = true;
    renderMissions(result.missions);
    showNotice("Plan créé et enregistré. ARGOS n’a exécuté aucune action.");
  } catch (error) { showNotice(error.message, true); }
  finally { createButton.disabled = false; }
});

$("#experiment-mode").addEventListener("change", populateExperimentCandidates);
$("#model-experiment-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = $("#experiment-run-button");
  const idleLabel = button.textContent;
  button.disabled = true;
  button.textContent = "Comparaison en cours…";
  try {
    const experiment = await api("/api/model-experiments", {
      method: "POST",
      body: JSON.stringify({
        mode: $("#experiment-mode").value,
        candidate_model: $("#experiment-candidate").value,
        prompts: $("#experiment-prompts").value
          .split(/\r?\n/)
          .map((prompt) => prompt.trim())
          .filter(Boolean),
      }),
    });
    $("#experiment-prompts").value = "";
    await loadModelExperiments();
    showNotice(
      `Suite de ${experiment.experiment.cases.length} cas enregistrée entre ${experiment.experiment.baseline_model} et ${experiment.experiment.candidate_model}. Aucun routage n'a été changé.`,
    );
  } catch (error) {
    showNotice(error.message, true);
  } finally {
    button.textContent = idleLabel;
    populateExperimentCandidates();
  }
});

$("#new-conversation").addEventListener("click", createConversation);

for (const tab of document.querySelectorAll(".tab")) {
  tab.addEventListener("click", async () => {
    document.querySelectorAll(".tab").forEach((item) => item.classList.toggle("active", item === tab));
    document.querySelectorAll(".panel").forEach((item) => item.classList.toggle("active", item.id === `panel-${tab.dataset.panel}`));
    $("#page-title").textContent = tab.textContent;
    if (tab.dataset.panel === "memory") await loadMemories();
    if (tab.dataset.panel === "knowledge") await loadKnowledge($("#knowledge-search").value);
    if (tab.dataset.panel === "persona") await loadPersona();
    if (tab.dataset.panel === "procedures") await loadProcedures();
    if (tab.dataset.panel === "software") {
      await loadSoftwareWindows();
      await loadSoftwareWorkflows();
    }
    if (tab.dataset.panel === "experiments") {
      try {
        await loadModelExperiments();
      } catch (error) { showNotice(error.message, true); }
    }
    if (tab.dataset.panel === "missions") {
      try {
        await loadMissions();
      } catch (error) { showNotice(error.message, true); }
    }
    if (tab.dataset.panel === "files") {
      try {
        await loadWorkspaceFiles();
      } catch (error) { showNotice(error.message, true); }
    }
  });
}

$("#interface-two-to-one").addEventListener("click", () => {
  setInterface("1", true);
});

$("#interface-one-to-two").addEventListener("click", () => {
  setInterface("2", true);
});

$("#interface-two-form").addEventListener("submit", (event) => {
  event.preventDefault();
  submitInterfaceTwoMessage($("#interface-two-input").value);
});

$("#interface-two-mic").addEventListener("click", () => {
  window.interfaceTwoVoiceRequested = true;
  const isRecording =
    audioRecorder && audioRecorder.state !== "inactive";
  $("#interface-two-mic").setAttribute(
    "aria-pressed",
    isRecording ? "false" : "true",
  );
  $("#jarvis-orb").classList.toggle("listening", !isRecording);
  $("#interface-two-status").textContent =
    isRecording ? "Arrêt de l'écoute" : "Écoute en cours";
  voiceInputButton.click();
});

const interfaceTwoVoiceButton = $("#interface-two-voice");
interfaceTwoVoiceButton.setAttribute(
  "aria-pressed",
  interfaceTwoVoiceEnabled ? "true" : "false",
);
interfaceTwoVoiceButton.textContent =
  interfaceTwoVoiceEnabled ? "Voix ARGOS active" : "Voix ARGOS coupée";
interfaceTwoVoiceButton.addEventListener("click", () => {
  interfaceTwoVoiceEnabled = !interfaceTwoVoiceEnabled;
  localStorage.setItem(
    "argos.interface2.voice",
    interfaceTwoVoiceEnabled ? "on" : "off",
  );
  interfaceTwoVoiceButton.setAttribute(
    "aria-pressed",
    interfaceTwoVoiceEnabled ? "true" : "false",
  );
  interfaceTwoVoiceButton.textContent =
    interfaceTwoVoiceEnabled ? "Voix ARGOS active" : "Voix ARGOS coupée";
  if (!interfaceTwoVoiceEnabled && supportsSpeechSynthesis) {
    window.speechSynthesis.cancel();
  }
  $("#jarvis-orb").classList.remove("speaking");
  $("#interface-two-status").textContent =
    interfaceTwoVoiceEnabled ? "Voix ARGOS réactivée" : "Voix ARGOS coupée";
});

Promise.all([
  api("/api/interface").then(({ interface }) => setInterface(interface, false)),
  api("/api/conversations").then(async ({ conversations: items }) => {
    conversations = items;
    activeConversationId = conversations[0].id;
    await loadActiveConversation();
  }),
  loadStatus(),
  loadPortableModels(),
  loadLocalImages(),
]).catch((error) => showNotice(error.message, true));
