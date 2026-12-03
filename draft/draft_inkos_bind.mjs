// InkOS 2.0 자료 연결 (LLM 없음). CLI 에 명령이 없어 core export 를 직접 부른다 (docs/inkos2_검증.md §4).
// node draft_inkos_bind.mjs <core dist index.js> <프로젝트 루트> <bookId> <프로젝트 안 상대 경로> <제목> <용도> <메모>
import { pathToFileURL } from "node:url";
const [core, root, book, file, title, use, note] = process.argv.slice(2);
const { ingestMaterial, bindBookReference, listBookReferences } = await import(pathToFileURL(core).href);
const asset = await ingestMaterial(root, { sourceKind: "file", filePath: file, title, purpose: "world-canon" });
await bindBookReference(root, book, { materialId: asset.id, uses: [use], note });
console.log(JSON.stringify({ materialId: asset.id, charCount: asset.charCount, bindings: (await listBookReferences(root, book)).manifest.bindings.length }));
