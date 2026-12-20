// react-router turbo-stream pool of model objects, as AiPASS's list-models loader sends it.
export function pool(models) {
  const flat = [[]];
  for (const m of models) {
    const obj = {};
    flat[0].push(flat.length);
    flat.push(obj);
    for (const [key, value] of Object.entries(m)) {
      flat.push(key, value);
      obj['_' + (flat.length - 2)] = flat.length - 1;
    }
  }
  return JSON.stringify(flat);
}
