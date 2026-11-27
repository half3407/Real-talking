export function readChatDebug(header, request) {
  const bytes = Uint8Array.from(atob(header), (char) => char.charCodeAt(0))
  const info = JSON.parse(new TextDecoder().decode(bytes))
  const injection = info.memory_inject
  if (injection) {
    const byId = new Map(request.memoryFacts.map(({ id, text }) => [id, text]))
    info.memory_inject = {
      ...injection,
      selected: (injection.selected || []).map((item) => ({ ...item, text: byId.get(item.id) })),
    }
  }
  return { ...info, sentQuery: request.ragQuery }
}
