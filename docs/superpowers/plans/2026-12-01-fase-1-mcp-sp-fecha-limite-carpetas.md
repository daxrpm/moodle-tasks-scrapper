# MCP de Super Productivity: fecha límite y carpetas — Plan de implementación (fase 1)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** El MCP escribe y lee la fecha límite de una tarea y crea proyectos dentro de una carpeta existente.

**Architecture:** Se amplían los reducers puros del dominio replicando a Super Productivity, que emiten las operaciones `HDL`, `HXD` y `MP`; las capas de aplicación y presentación solo las exponen. La reproducción del formato dividido aprende esas operaciones y las del árbol de carpetas.

**Tech Stack:** TypeScript 5.8, Node >= 20.11, `@modelcontextprotocol/sdk`, zod 3, vitest 3.

**Spec:** `/home/daxrpm/Desktop/Projects/moodle-tasks-scrapper/docs/superpowers/specs/2026-12-01-moodle-sp-sync-design.md` (secciones 7 y 11)

## Global Constraints

- Repo de trabajo: `/home/daxrpm/Desktop/Projects/superproductivity-mcp-nextcloud`. Todas las rutas son relativas a él.
- Rama: `feat/deadline-folders`, creada desde `main`. No hacer push sin que Dax lo pida.
- Sin dependencias nuevas.
- `deadlineDay` y `deadlineWithTime` son excluyentes.
- Las operaciones emitidas no llevan `autoPlanToday`: el MCP no planifica en Hoy.
- La carpeta indicada al crear un proyecto debe existir; no se crean carpetas.
- `src/domain` no hace E/S.
- No leer ni imprimir el contenido de `.env`.
- Cada commit termina con `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.

## File Structure

| Archivo | Responsabilidad |
|---|---|
| `src/domain/sync/action-codes.ts` | Códigos emitidos: añade `HDL`, `HXD` |
| `src/domain/reducers/task.ts` | `addTask` con fecha límite, `setDeadline`, `removeDeadline` |
| `src/domain/reducers/menu-tree.ts` (nuevo) | Leer y transformar el árbol de carpetas |
| `src/domain/reducers/project.ts` | `addProject` dentro de carpeta |
| `src/application/read-models.ts` | `TaskView.deadline`, `ProjectView.folder` |
| `src/application/services/task-service.ts` | Caso de uso de fecha límite |
| `src/presentation/mcp/schemas.ts`, `register-tools.ts` | Herramientas |
| `src/infrastructure/sync/operation-replay.ts` | `HDL`, `HXD`, `MP`, `MG`, `MU`, `MD` |

---

### Task 1: Fecha límite en el dominio

**Files:**
- Modify: `src/domain/sync/action-codes.ts` (objeto `EMITTED_ACTION_CODE`)
- Modify: `src/domain/reducers/task.ts`
- Test: `tests/unit/domain/task-deadline.test.ts` (nuevo)

**Interfaces:**
- Consumes: `addTask`, `ReducerContext`, `patchTask` (alias de `updateTask` de `shared.ts`).
- Produces:
  - `type DeadlineInput = { deadlineDay: string } | { deadlineWithTime: number }`
  - `AddTaskInput.deadlineDay?: string`, `AddTaskInput.deadlineWithTime?: number`
  - `setDeadline(state, taskId, deadline: DeadlineInput, ctx): TaskMutationResult`
  - `removeDeadline(state, taskId, ctx): TaskMutationResult`

- [ ] **Step 1: Preparar rama y línea base**

```bash
cd /home/daxrpm/Desktop/Projects/superproductivity-mcp-nextcloud && git switch -c feat/deadline-folders && npm ci && npm run verify
```

Expected: `verify` termina con código 0. Si falla antes de tocar nada, detenerse y reportar la salida.

- [ ] **Step 2: Escribir los tests que fallan**

Crear `tests/unit/domain/task-deadline.test.ts`:

```ts
import { describe, expect, it } from 'vitest';
import {
  addTask,
  removeDeadline,
  setDeadline,
} from '../../../src/domain/reducers/task.js';
import { NotFoundError, ValidationError } from '../../../src/domain/errors.js';
import {
  FIXED_NOW,
  FIXED_TODAY,
  makeContext,
  makeState,
  makeTask,
} from '../../support/fakes.js';
import type { Task } from '../../../src/domain/model/app-state.js';

const DEADLINE = FIXED_NOW + 3_600_000;

const withTask = (overrides: Partial<Task> = {}) =>
  makeState({ tasks: [makeTask({ id: 't1', ...overrides })] });

describe('addTask with a deadline', () => {
  it('stores it on the task carried by the HA operation', () => {
    const { task, operations } = addTask(
      makeState(),
      { title: 'Deber', deadlineWithTime: DEADLINE },
      makeContext(),
    );
    expect(task.deadlineWithTime).toBe(DEADLINE);
    expect(operations[0]?.p.actionPayload).toMatchObject({
      task: { deadlineWithTime: DEADLINE },
    });
    expect(operations[0]?.p.actionPayload).not.toHaveProperty('autoPlanToday');
  });

  it('does not plan a task due today into Today', () => {
    const { task, state } = addTask(
      makeState(),
      { title: 'Deber', deadlineDay: FIXED_TODAY },
      makeContext(),
    );
    expect(task.dueDay).toBeUndefined();
    expect(state.tag.entities['TODAY']?.taskIds).toEqual([]);
  });

  it('keeps the deadline on a subtask', () => {
    const { task } = addTask(
      withTask(),
      { title: 'Parte', parentId: 't1', deadlineDay: '2026-12-04' },
      makeContext(),
    );
    expect(task.deadlineDay).toBe('2026-12-04');
  });

  it('rejects both deadline forms at once', () => {
    expect(() =>
      addTask(
        makeState(),
        { title: 'Deber', deadlineDay: '2026-12-04', deadlineWithTime: DEADLINE },
        makeContext(),
      ),
    ).toThrow(ValidationError);
  });
});

describe('setDeadline', () => {
  it('emits the exact HDL operation', () => {
    const { operations } = setDeadline(
      withTask(),
      't1',
      { deadlineWithTime: DEADLINE },
      makeContext(),
    );
    expect(operations).toEqual([
      {
        id: 'test-op-1',
        a: 'HDL',
        o: 'UPD',
        e: 'TASK',
        d: 't1',
        ds: ['t1'],
        c: 'MCP_TEST01',
        v: { MCP_TEST01: 1 },
        t: FIXED_NOW,
        s: 4,
        p: {
          actionPayload: { taskId: 't1', deadlineWithTime: DEADLINE },
          entityChanges: [],
        },
      },
    ]);
  });

  it('replaces the other form and drops the deadline reminder', () => {
    const { task } = setDeadline(
      withTask({ deadlineDay: '2026-12-01', deadlineRemindAt: 1 }),
      't1',
      { deadlineWithTime: DEADLINE },
      makeContext(),
    );
    expect(task.deadlineWithTime).toBe(DEADLINE);
    expect(task.deadlineDay).toBeUndefined();
    expect(task.deadlineRemindAt).toBeUndefined();
  });

  it('leaves the schedule untouched', () => {
    const { task } = setDeadline(
      withTask({ dueDay: '2026-12-02' }),
      't1',
      { deadlineDay: '2026-12-04' },
      makeContext(),
    );
    expect(task.dueDay).toBe('2026-12-02');
  });

  it('rejects a non-finite timestamp', () => {
    expect(() =>
      setDeadline(withTask(), 't1', { deadlineWithTime: Number.NaN }, makeContext()),
    ).toThrow(ValidationError);
  });

  it('fails for a missing task', () => {
    expect(() =>
      setDeadline(makeState(), 'nope', { deadlineDay: '2026-12-04' }, makeContext()),
    ).toThrow(NotFoundError);
  });
});

describe('removeDeadline', () => {
  it('clears every deadline field and emits HXD', () => {
    const { task, operations } = removeDeadline(
      withTask({ deadlineWithTime: DEADLINE, deadlineRemindAt: 1 }),
      't1',
      makeContext(),
    );
    expect(task.deadlineWithTime).toBeUndefined();
    expect(task.deadlineRemindAt).toBeUndefined();
    expect(operations.map((op) => op.a)).toEqual(['HXD']);
    expect(operations[0]?.p.actionPayload).toEqual({ taskId: 't1' });
  });

  it('fails for a missing task', () => {
    expect(() => removeDeadline(makeState(), 'nope', makeContext())).toThrow(
      NotFoundError,
    );
  });
});
```

- [ ] **Step 3: Verificar que fallan**

Run: `npx vitest run tests/unit/domain/task-deadline.test.ts`
Expected: FAIL (`setDeadline is not a function`).

- [ ] **Step 4: Implementar**

En `src/domain/sync/action-codes.ts`, dentro de `EMITTED_ACTION_CODE`, tras `taskRemoveFromToday`:

```ts
  /** `[Task Shared] setDeadline` — set a hard deadline. */
  taskSetDeadline: 'HDL',
  /** `[Task Shared] removeDeadline` — clear a deadline. */
  taskRemoveDeadline: 'HXD',
```

En `src/domain/reducers/task.ts`, añadir a `AddTaskInput`:

```ts
  /** All-day deadline, `YYYY-MM-DD`. Mutually exclusive with `deadlineWithTime`. */
  readonly deadlineDay?: string;
  /** Timed deadline, epoch ms. Mutually exclusive with `deadlineDay`. */
  readonly deadlineWithTime?: number;
```

Añadir antes de `addTask`:

```ts
/** A deadline is either a day or a moment, never both. */
export type DeadlineInput =
  | { readonly deadlineDay: string; readonly deadlineWithTime?: never }
  | { readonly deadlineWithTime: number; readonly deadlineDay?: never };

const assertDeadline = (
  deadlineDay: string | undefined,
  deadlineWithTime: number | undefined,
): void => {
  if (deadlineDay !== undefined && deadlineWithTime !== undefined) {
    throw new ValidationError(
      'A task cannot have both deadlineDay and deadlineWithTime; they are mutually exclusive.',
    );
  }
  if (deadlineWithTime !== undefined && !Number.isFinite(deadlineWithTime)) {
    throw new ValidationError('deadlineWithTime must be a valid timestamp.');
  }
};

const deadlineFields = (input: AddTaskInput): Partial<TaskFields> => ({
  ...(input.deadlineDay === undefined ? {} : { deadlineDay: input.deadlineDay }),
  ...(input.deadlineWithTime === undefined
    ? {}
    : { deadlineWithTime: input.deadlineWithTime }),
});
```

En `addTask`, antes del `return`:

```ts
  assertDeadline(input.deadlineDay, input.deadlineWithTime);
```

En `addTopLevelTask`, dentro del literal `task`, tras la línea de `remindAt`:

```ts
    ...deadlineFields(input),
```

En `addSubTask`, dentro del literal `task`, tras la línea de `notes`:

```ts
    ...deadlineFields(input),
```

Al final del archivo, junto a las demás funciones exportadas:

```ts
const requireTask = (state: AppState, taskId: string): Task => {
  const task = getTask(state, taskId);
  if (task === undefined) {
    throw new NotFoundError('Task', taskId);
  }
  return task;
};

/**
 * Sets a hard deadline, independent of the schedule.
 *
 * Upstream can also plan the task into Today here, but only when the action
 * carries `autoPlanToday`. We omit it, so neither side plans anything.
 */
export const setDeadline = (
  state: AppState,
  taskId: string,
  deadline: DeadlineInput,
  ctx: ReducerContext,
): TaskMutationResult => {
  assertDeadline(deadline.deadlineDay, deadline.deadlineWithTime);
  requireTask(state, taskId);

  const next = patchTask(state, taskId, {
    deadlineDay: deadline.deadlineDay,
    deadlineWithTime: deadline.deadlineWithTime,
    deadlineRemindAt: undefined,
  });
  const operation = ctx.operations.create({
    actionCode: EMITTED_ACTION_CODE.taskSetDeadline,
    opType: OpType.Update,
    entityType: EntityType.Task,
    entityId: taskId,
    actionPayload: { taskId, ...deadline },
  });

  return { state: next, operations: [operation], task: requireTask(next, taskId) };
};

/** Removes a deadline and its reminder. */
export const removeDeadline = (
  state: AppState,
  taskId: string,
  ctx: ReducerContext,
): TaskMutationResult => {
  requireTask(state, taskId);

  const next = patchTask(state, taskId, {
    deadlineDay: undefined,
    deadlineWithTime: undefined,
    deadlineRemindAt: undefined,
  });
  const operation = ctx.operations.create({
    actionCode: EMITTED_ACTION_CODE.taskRemoveDeadline,
    opType: OpType.Update,
    entityType: EntityType.Task,
    entityId: taskId,
    actionPayload: { taskId },
  });

  return { state: next, operations: [operation], task: requireTask(next, taskId) };
};
```

- [ ] **Step 5: Verificar que pasan**

Run: `npx vitest run tests/unit/domain && npm run typecheck`
Expected: PASS, sin errores de tipos.

- [ ] **Step 6: Commit**

```bash
npx prettier --write src tests && git add src tests && git commit -m "feat(domain): add task deadlines

Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"
```

---

### Task 2: Herramientas de fecha límite

**Files:**
- Modify: `src/application/read-models.ts`
- Modify: `src/application/services/task-service.ts`
- Modify: `src/presentation/mcp/schemas.ts`, `src/presentation/mcp/register-tools.ts`
- Test: `tests/integration/mcp-tools.test.ts`

**Interfaces:**
- Consumes: `DeadlineInput`, `setDeadline`, `removeDeadline` (Task 1).
- Produces:
  - `TaskView.deadline: DueView` (`{kind: 'none'|'day'|'time', day?, at?, isToday, isOverdue}`)
  - `TaskService.setDeadline(taskId, deadline: DeadlineInput | null): Promise<TaskWriteResult>`
  - Herramientas `sp_create_task {deadlineDay?, deadlineAt?}` y `sp_set_deadline {taskId, deadlineDay?, deadlineAt?, clear?}`, que responden `{task, syncVersion, attempts}`

- [ ] **Step 1: Escribir los tests que fallan**

En `tests/integration/mcp-tools.test.ts`, en la lista esperada de `exposes the full surface`, insertar `'sp_set_deadline',` entre `'sp_schedule_task',` y `'sp_sync_status',`. Añadir al final del archivo:

```ts
describe('deadlines', () => {
  interface Written {
    task: {
      id: string;
      deadline: { kind: string; at?: string; day?: string };
      due: { kind: string };
    };
  }

  beforeEach(async () => {
    fixture = await connect();
  });

  const create = async (args: Record<string, unknown>) =>
    fixture.client.callTool({
      name: 'sp_create_task',
      arguments: { title: 'Deber 3', ...args },
    });

  it('creates a task with a timed deadline and no schedule', async () => {
    const { task } = parse<Written>(
      await create({ deadlineAt: '2026-12-04T23:59:00-05:00' }),
    );
    expect(task.deadline).toMatchObject({
      kind: 'time',
      at: '2026-12-05T04:59:00.000Z',
    });
    expect(task.due.kind).toBe('none');
  });

  it('changes and then clears a deadline', async () => {
    const { task } = parse<Written>(await create({}));
    const changed = parse<Written>(
      await fixture.client.callTool({
        name: 'sp_set_deadline',
        arguments: { taskId: task.id, deadlineDay: '2026-12-10' },
      }),
    );
    expect(changed.task.deadline).toMatchObject({ kind: 'day', day: '2026-12-10' });

    const cleared = parse<Written>(
      await fixture.client.callTool({
        name: 'sp_set_deadline',
        arguments: { taskId: task.id, clear: true },
      }),
    );
    expect(cleared.task.deadline.kind).toBe('none');
  });

  it('rejects both forms at once', async () => {
    const result = await create({
      deadlineDay: '2026-12-04',
      deadlineAt: '2026-12-04T23:59:00-05:00',
    });
    expect(isError(result)).toBe(true);
  });

  it('rejects a call that says nothing about the new deadline', async () => {
    const { task } = parse<Written>(await create({}));
    const result = await fixture.client.callTool({
      name: 'sp_set_deadline',
      arguments: { taskId: task.id },
    });
    expect(isError(result)).toBe(true);
  });
});
```

- [ ] **Step 2: Verificar que fallan**

Run: `npx vitest run tests/integration/mcp-tools.test.ts`
Expected: FAIL (falta `sp_set_deadline`; `deadline` es `undefined`).

- [ ] **Step 3: Implementar la vista y el servicio**

En `read-models.ts`, añadir a `TaskView` tras `due`:

```ts
  readonly deadline: DueView;
```

Tras `describeDue`:

```ts
/** A deadline resolves like a schedule, from its own pair of fields. */
const describeDeadline = (task: Task, ctx: ProjectionContext): DueView =>
  describeDue(
    { ...task, dueDay: task.deadlineDay, dueWithTime: task.deadlineWithTime },
    ctx,
  );
```

En `toTaskView`, tras `due: describeDue(task, ctx),`:

```ts
  deadline: describeDeadline(task, ctx),
```

En `task-service.ts`, importar `removeDeadline`, `setDeadline` y `type DeadlineInput` desde `../../domain/reducers/task.js`, y añadir tras `setDone`:

```ts
  /** Sets the deadline, or removes it when given `null`. */
  async setDeadline(
    taskId: string,
    deadline: DeadlineInput | null,
  ): Promise<TaskWriteResult> {
    const outcome = await this.workspace.mutate('set_deadline', (state, ctx) =>
      deadline === null
        ? removeDeadline(state, taskId, ctx)
        : setDeadline(state, taskId, deadline, ctx),
    );
    return this.#describe(taskId, outcome.commit.syncVersion, outcome.attempts);
  }
```

- [ ] **Step 4: Implementar las herramientas**

En `schemas.ts`, antes de `createTaskShape`:

```ts
const deadlineShape = {
  deadlineDay: isoDay
    .optional()
    .describe(
      'Hard deadline as a date. Not a schedule. Mutually exclusive with deadlineAt.',
    ),
  deadlineAt: isoDateTime
    .optional()
    .describe(
      'Hard deadline at a specific time, e.g. 2026-12-04T23:59:00-05:00. Mutually ' +
        'exclusive with deadlineDay.',
    ),
};
```

Añadir `...deadlineShape,` dentro de `createTaskShape` tras `remindAt`, y tras `scheduleTaskShape`:

```ts
export const setDeadlineShape = {
  taskId: z.string().min(1),
  ...deadlineShape,
  clear: z
    .boolean()
    .default(false)
    .describe('Remove the deadline. Ignores the other fields.'),
};
```

En `register-tools.ts`, importar `setDeadlineShape` y `type DeadlineInput` (añadirlo al import de `../../domain/reducers/task.js`). En el manejador de `sp_create_task`, dentro del literal `input`, tras `remindAt`:

```ts
        ...toDeadline(args.deadlineDay, args.deadlineAt),
```

Tras el registro de `sp_schedule_task`:

```ts
  server.registerTool(
    'sp_set_deadline',
    {
      title: 'Set a task deadline',
      description:
        'Sets the hard deadline of a task (deadlineDay or deadlineAt), or removes it ' +
        'with clear=true. A deadline is when the work must be finished; to say when it ' +
        'will be worked on, use sp_schedule_task instead.',
      inputSchema: setDeadlineShape,
      annotations: { readOnlyHint: false, destructiveHint: false, idempotentHint: true },
    },
    guarded(logger, async (args) => {
      if (args.clear) {
        return ok(await tasks.setDeadline(args.taskId, null));
      }
      const deadline = toDeadline(args.deadlineDay, args.deadlineAt);
      if (deadline === undefined) {
        throw new ValidationError('Provide deadlineDay, deadlineAt, or clear=true.');
      }
      return ok(await tasks.setDeadline(args.taskId, deadline));
    }),
  );
```

Junto a `assertScheduleIsUnambiguous`:

```ts
/** Turns the two optional tool arguments into at most one deadline. */
const toDeadline = (
  deadlineDay: string | undefined,
  deadlineAt: string | undefined,
): DeadlineInput | undefined => {
  if (deadlineDay !== undefined && deadlineAt !== undefined) {
    throw new ValidationError('Pass either deadlineDay or deadlineAt, not both.');
  }
  if (deadlineDay !== undefined) {
    return { deadlineDay };
  }
  const at = isoToEpoch(deadlineAt);
  return at === undefined ? undefined : { deadlineWithTime: at };
};
```

- [ ] **Step 5: Verificar que pasan**

Run: `npx prettier --write src tests && npm run verify`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add src tests && git commit -m "feat(mcp): expose task deadlines

Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"
```

---

### Task 3: Proyectos dentro de carpetas

**Files:**
- Create: `src/domain/reducers/menu-tree.ts`
- Modify: `src/domain/reducers/project.ts`
- Modify: `src/application/read-models.ts`
- Modify: `src/presentation/mcp/schemas.ts`, `src/presentation/mcp/register-tools.ts`
- Test: `tests/unit/domain/menu-tree.test.ts` (nuevo), `tests/integration/mcp-tools.test.ts`

**Interfaces:**
- Consumes: `addProject`, `toProjectView`.
- Produces:
  - `menu-tree.ts`: `MenuTreeNode`, `MenuTreeKey = 'projectTree' | 'tagTree'`, `readTree(state, key)`, `writeTree(state, key, tree)`, `requireFolder(tree, name)`, `appendToFolder(tree, folderId, node)`, `parentFolderName(tree, itemId)`, `renameFolder(tree, folderId, name)`, `removeFolder(tree, folderId)`
  - `AddProjectInput.folderName?: string`, `ProjectView.folder?: string`
  - Herramienta `sp_create_project {folder?}`

- [ ] **Step 1: Escribir los tests que fallan**

Crear `tests/unit/domain/menu-tree.test.ts`:

```ts
import { describe, expect, it } from 'vitest';
import { addProject } from '../../../src/domain/reducers/project.js';
import {
  parentFolderName,
  readTree,
  removeFolder,
  renameFolder,
  type MenuTreeNode,
} from '../../../src/domain/reducers/menu-tree.js';
import { toProjectView } from '../../../src/application/read-models.js';
import { NotFoundError, ValidationError } from '../../../src/domain/errors.js';
import { makeContext, makeState } from '../../support/fakes.js';

const folder = (
  id: string,
  name: string,
  children: MenuTreeNode[] = [],
): MenuTreeNode => ({
  k: 'f',
  id,
  name,
  children,
});

const stateWith = (projectTree: MenuTreeNode[]) =>
  makeState({ extraSlices: { menuTree: { projectTree, tagTree: [] } } });

describe('addProject inside a folder', () => {
  it('places the project under the folder and sends that tree in MP', () => {
    const { state, operations, project } = addProject(
      stateWith([folder('f1', 'EPN')]),
      { title: 'Redes', folderName: 'epn' },
      makeContext(),
    );
    const expected = [
      folder('f1', 'EPN', [{ k: 'p', id: project.id, projectId: project.id }]),
    ];
    expect(readTree(state, 'projectTree')).toEqual(expected);
    expect(operations[1]?.p.actionPayload).toEqual({ tree: expected });
    expect(toProjectView(project, state).folder).toBe('EPN');
  });

  it('finds a nested folder', () => {
    const { state, project } = addProject(
      stateWith([folder('f0', 'Uni', [folder('f1', 'EPN')])]),
      { title: 'Redes', folderName: 'EPN' },
      makeContext(),
    );
    expect(parentFolderName(readTree(state, 'projectTree'), project.id)).toBe('EPN');
  });

  it('fails when the folder does not exist', () => {
    expect(() =>
      addProject(stateWith([]), { title: 'Redes', folderName: 'EPN' }, makeContext()),
    ).toThrow(NotFoundError);
  });

  it('refuses to guess between two folders with the same name', () => {
    expect(() =>
      addProject(
        stateWith([folder('f1', 'EPN'), folder('f2', 'epn')]),
        { title: 'Redes', folderName: 'EPN' },
        makeContext(),
      ),
    ).toThrow(ValidationError);
  });

  it('omits folder for a project at the top level', () => {
    const { state, project } = addProject(
      stateWith([]),
      { title: 'Suelto' },
      makeContext(),
    );
    expect(toProjectView(project, state)).not.toHaveProperty('folder');
  });
});

describe('folder edits', () => {
  const tree = [folder('f0', 'Uni', [folder('f1', 'EPN')])];

  it('renames a nested folder', () => {
    expect(renameFolder(tree, 'f1', 'Poli')).toEqual([
      folder('f0', 'Uni', [folder('f1', 'Poli')]),
    ]);
  });

  it('removes a nested folder', () => {
    expect(removeFolder(tree, 'f1')).toEqual([folder('f0', 'Uni')]);
  });
});
```

Añadir al final de `tests/integration/mcp-tools.test.ts`:

```ts
describe('project folders', () => {
  beforeEach(async () => {
    fixture = await connect();
  });

  it('reports a missing folder instead of creating the project', async () => {
    const result = await fixture.client.callTool({
      name: 'sp_create_project',
      arguments: { title: 'Redes', folder: 'No existe' },
    });
    expect(isError(result)).toBe(true);

    const projects = parse<{ title: string }[]>(
      await fixture.client.callTool({ name: 'sp_list_projects', arguments: {} }),
    );
    expect(projects.map((project) => project.title)).not.toContain('Redes');
  });
});
```

- [ ] **Step 2: Verificar que fallan**

Run: `npx vitest run tests/unit/domain/menu-tree.test.ts tests/integration/mcp-tools.test.ts`
Expected: FAIL (no existe `menu-tree.js`; el proyecto `Redes` se crea).

- [ ] **Step 3: Crear `src/domain/reducers/menu-tree.ts`**

```ts
import type { AppState } from '../model/app-state.js';
import { NotFoundError, ValidationError } from '../errors.js';

/**
 * The sidebar tree: folders (`k: 'f'`) holding projects or tags.
 *
 * Every transform returns a new tree and preserves fields we do not model.
 */
export interface MenuTreeNode {
  readonly k: string;
  readonly id: string;
  readonly name?: string;
  readonly children?: readonly MenuTreeNode[];
  readonly [unmodelledField: string]: unknown;
}

export type MenuTreeKey = 'projectTree' | 'tagTree';

const FOLDER = 'f';

const asRecord = (value: unknown): Record<string, unknown> =>
  typeof value === 'object' && value !== null ? (value as Record<string, unknown>) : {};

/** Reads one tree. Real sync files may omit it entirely. */
export const readTree = (state: AppState, key: MenuTreeKey): MenuTreeNode[] => {
  const tree = asRecord(state['menuTree'])[key];
  return Array.isArray(tree) ? (tree as MenuTreeNode[]) : [];
};

export const writeTree = (
  state: AppState,
  key: MenuTreeKey,
  tree: readonly MenuTreeNode[],
): AppState => ({
  ...state,
  menuTree: { ...asRecord(state['menuTree']), [key]: tree },
});

const findFolders = (tree: readonly MenuTreeNode[], name: string): MenuTreeNode[] =>
  tree.flatMap((node) => {
    if (node.k !== FOLDER) {
      return [];
    }
    const matches = node.name?.trim().toLowerCase() === name;
    return [...(matches ? [node] : []), ...findFolders(node.children ?? [], name)];
  });

/** The single folder with this name, ignoring case. */
export const requireFolder = (
  tree: readonly MenuTreeNode[],
  name: string,
): MenuTreeNode => {
  const [first, ...others] = findFolders(tree, name.trim().toLowerCase());
  if (first === undefined) {
    throw new NotFoundError('Folder', name);
  }
  if (others.length > 0) {
    throw new ValidationError(
      `More than one folder is named "${name}"; rename one in Super Productivity.`,
    );
  }
  return first;
};

const mapFolder = (
  tree: readonly MenuTreeNode[],
  folderId: string,
  change: (folder: MenuTreeNode) => MenuTreeNode,
): MenuTreeNode[] =>
  tree.map((node) => {
    if (node.k !== FOLDER) {
      return node;
    }
    if (node.id === folderId) {
      return change(node);
    }
    return { ...node, children: mapFolder(node.children ?? [], folderId, change) };
  });

export const appendToFolder = (
  tree: readonly MenuTreeNode[],
  folderId: string,
  child: MenuTreeNode,
): MenuTreeNode[] =>
  mapFolder(tree, folderId, (folder) => ({
    ...folder,
    children: [...(folder.children ?? []), child],
  }));

export const renameFolder = (
  tree: readonly MenuTreeNode[],
  folderId: string,
  name: string,
): MenuTreeNode[] => mapFolder(tree, folderId, (folder) => ({ ...folder, name }));

export const removeFolder = (
  tree: readonly MenuTreeNode[],
  folderId: string,
): MenuTreeNode[] =>
  tree
    .filter((node) => !(node.k === FOLDER && node.id === folderId))
    .map((node) =>
      node.k === FOLDER
        ? { ...node, children: removeFolder(node.children ?? [], folderId) }
        : node,
    );

/** Name of the folder directly holding an item, if it sits in one. */
export const parentFolderName = (
  tree: readonly MenuTreeNode[],
  itemId: string,
  parent?: string,
): string | undefined => {
  for (const node of tree) {
    if (node.k === FOLDER) {
      const found = parentFolderName(node.children ?? [], itemId, node.name);
      if (found !== undefined) {
        return found;
      }
    } else if (node.id === itemId) {
      return parent;
    }
  }
  return undefined;
};
```

- [ ] **Step 4: Usarlo en el reducer y la vista**

En `project.ts`: añadir a `AddProjectInput`:

```ts
  /** Existing sidebar folder to put the project in. */
  readonly folderName?: string;
```

Importar `appendToFolder, readTree, requireFolder, writeTree` desde `./menu-tree.js`. Sustituir desde `const next: AppState = ...` hasta el final de `const withMenu` por:

```ts
  const next: AppState = { ...state, project: addOne(state.project, id, project) };
  const tree = readTree(next, 'projectTree');
  const node = { k: 'p', id, projectId: id };
  const nextTree =
    input.folderName === undefined
      ? [...tree, node]
      : appendToFolder(tree, requireFolder(tree, input.folderName).id, node);
  const withMenu = writeTree(next, 'projectTree', nextTree);
```

Borrar la función `readProjectTree` y su comentario al final del archivo.

En `read-models.ts`: importar `parentFolderName, readTree` desde `../domain/reducers/menu-tree.js`; añadir a `ProjectView`:

```ts
  /** Sidebar folder directly holding the project. */
  readonly folder?: string;
```

Sustituir `toProjectView` por:

```ts
export const toProjectView = (project: Project, state: AppState): ProjectView => {
  const folder = parentFolderName(readTree(state, 'projectTree'), project.id);
  return {
    id: project.id,
    title: project.title,
    isArchived: project.isArchived,
    hasBacklog: project.isEnableBacklog,
    taskCount: project.taskIds.length,
    openTaskCount: project.taskIds.filter(
      (taskId) => getTask(state, taskId)?.isDone === false,
    ).length,
    backlogCount: project.backlogTaskIds.length,
    ...(folder === undefined ? {} : { folder }),
  };
};
```

- [ ] **Step 5: Exponer el parámetro**

En `createProjectShape`:

```ts
  folder: z
    .string()
    .min(1)
    .optional()
    .describe(
      'Name of an existing sidebar folder for the new project. Folders are not created.',
    ),
```

En el manejador de `sp_create_project`, dentro del objeto pasado a `createProject`:

```ts
          ...(args.folder === undefined ? {} : { folderName: args.folder }),
```

- [ ] **Step 6: Verificar y commit**

Run: `npx prettier --write src tests && npm run verify`
Expected: PASS.

```bash
git add src tests && git commit -m "feat: create projects inside sidebar folders

Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"
```

---

### Task 4: Reproducción en el formato dividido

Hoy `MENU_TREE` se ignora al reproducir. Entre compactaciones, `addProject` enviaría en `MP` un árbol viejo y **borraría carpetas** creadas desde la app.

**Files:**
- Modify: `src/infrastructure/sync/operation-replay.ts`
- Test: `tests/unit/infrastructure/operation-replay.test.ts`, `tests/integration/sync-round-trip.test.ts`

**Interfaces:**
- Consumes: `readTree`, `writeTree`, `renameFolder`, `removeFolder`, `MenuTreeNode` (Task 3); `toDayString` y `getTask` de `shared.ts`.
- Produces: `replayOperations` aplica `HDL`, `HXD`, `MP`, `MG`, `MU`, `MD`.

- [ ] **Step 1: Escribir los tests que fallan**

Añadir a `operation-replay.test.ts` (importar `readTree` desde `../../../src/domain/reducers/menu-tree.js`):

```ts
describe('deadlines', () => {
  const base = () => makeState({ tasks: [makeTask({ id: 't1', deadlineDay: '2026-01-01' })] });

  it('applies a timed deadline and drops the all-day one', () => {
    const { state } = replayOperations(
      base(),
      [op({ a: 'HDL', p: payload({ taskId: 't1', deadlineWithTime: FIXED_NOW }) })],
      FIXED_TODAY,
    );
    expect(state.task.entities['t1']?.deadlineWithTime).toBe(FIXED_NOW);
    expect(state.task.entities['t1']?.deadlineDay).toBeUndefined();
  });

  it('removes a deadline', () => {
    const { state } = replayOperations(
      base(),
      [op({ a: 'HXD', p: payload({ taskId: 't1' }) })],
      FIXED_TODAY,
    );
    expect(state.task.entities['t1']?.deadlineDay).toBeUndefined();
  });

  it('reports a deadline that upstream would also plan into Today', () => {
    const result = replayOperations(
      base(),
      [
        op({
          a: 'HDL',
          p: payload({
            taskId: 't1',
            deadlineDay: FIXED_TODAY,
            autoPlanToday: FIXED_TODAY,
          }),
        }),
      ],
      FIXED_TODAY,
    );
    expect(result.unhandledActionCodes).toEqual(['HDL']);
  });
});

describe('menu tree', () => {
  const epn = { k: 'f', id: 'f1', name: 'EPN', children: [] };
  const treeOp = (a: string, actionPayload: Record<string, unknown>) =>
    op({ a, e: 'MENU_TREE', p: payload(actionPayload) });

  it('replaces, renames and deletes folders', () => {
    const replaced = replayOperations(
      makeState(),
      [treeOp('MP', { tree: [epn] })],
      FIXED_TODAY,
    );
    expect(readTree(replaced.state, 'projectTree')).toEqual([epn]);

    const renamed = replayOperations(
      replaced.state,
      [treeOp('MU', { folderId: 'f1', name: 'Poli', treeType: 'p' })],
      FIXED_TODAY,
    );
    expect(readTree(renamed.state, 'projectTree')[0]?.name).toBe('Poli');

    const deleted = replayOperations(
      renamed.state,
      [treeOp('MD', { folderId: 'f1', treeType: 'p' })],
      FIXED_TODAY,
    );
    expect(readTree(deleted.state, 'projectTree')).toEqual([]);
  });

  it('keeps the tag tree separate', () => {
    const { state } = replayOperations(
      makeState(),
      [treeOp('MG', { tree: [epn] })],
      FIXED_TODAY,
    );
    expect(readTree(state, 'tagTree')).toEqual([epn]);
    expect(readTree(state, 'projectTree')).toEqual([]);
  });

  it('reports a malformed tree operation', () => {
    const result = replayOperations(
      makeState(),
      [treeOp('MP', {}), treeOp('MD', { folderId: 'f1', treeType: 'x' })],
      FIXED_TODAY,
    );
    expect(result.unhandledActionCodes).toEqual(['MD', 'MP']);
  });
});
```

Añadir a `sync-round-trip.test.ts` (reutilizar sus imports; añadir los que falten de `createHarness`, `seedSplitFiles`, `addProject`, `makeState`, `FIXED_NOW`):

```ts
describe('folders in the split layout', () => {
  it('builds on a folder created since the last compaction', async () => {
    const epn = { k: 'f', id: 'f1', name: 'EPN', children: [] };
    const harness = createHarness(() => undefined);
    await seedSplitFiles(harness.store, makeState(), {
      // Newer than the snapshot, so these operations are still pending.
      opsSyncVersion: 11,
      pendingOps: [
        {
          id: 'remote-op-1',
          a: 'MP',
          o: 'UPD',
          e: 'MENU_TREE',
          d: 'projectTree',
          c: 'OTHER_DEVICE',
          v: { OTHER_DEVICE: 6 },
          t: FIXED_NOW - 60_000,
          s: 4,
          sv: 11,
          p: { actionPayload: { tree: [epn] }, entityChanges: [] },
        },
      ],
    });

    const outcome = await harness.workspace.mutate('create_project', (state, ctx) =>
      addProject(state, { title: 'Redes', folderName: 'EPN' }, ctx),
    );

    const menuOp = outcome.result.operations[1];
    expect(menuOp?.p.actionPayload).toMatchObject({
      tree: [{ id: 'f1', children: [{ id: outcome.result.project.id }] }],
    });
  });
});
```

- [ ] **Step 2: Verificar que fallan**

Run: `npx vitest run tests/unit/infrastructure/operation-replay.test.ts tests/integration/sync-round-trip.test.ts`
Expected: FAIL (`HDL` y `HXD` sin aplicar; árbol vacío; `Folder not found: EPN`).

- [ ] **Step 3: Implementar**

En `operation-replay.ts`:

1. Quitar `'MENU_TREE',` de `IRRELEVANT_ENTITY_TYPES`.
2. Importar `toDayString` junto a los demás helpers de `shared.js`, y:

```ts
import {
  readTree,
  removeFolder,
  renameFolder,
  writeTree,
  type MenuTreeKey,
  type MenuTreeNode,
} from '../../domain/reducers/menu-tree.js';
```

3. Antes de `default:` en `applyOperation`:

```ts
    case 'HDL':
      return applyDeadlineSet(state, payload);
    case 'HXD':
      return applyDeadlineRemove(state, payload);
    case 'MP':
      return applyTreeReplace(state, 'projectTree', payload);
    case 'MG':
      return applyTreeReplace(state, 'tagTree', payload);
    case 'MU':
      return applyFolderRename(state, payload);
    case 'MD':
      return applyFolderDelete(state, payload);
```

4. Al final del archivo:

```ts
const applyDeadlineSet = (
  state: AppState,
  payload: Record<string, unknown>,
): AppState | null => {
  const { taskId, deadlineDay, deadlineWithTime, deadlineRemindAt, autoPlanToday } =
    payload;
  const day = typeof deadlineDay === 'string' ? deadlineDay : undefined;
  const at = typeof deadlineWithTime === 'number' ? deadlineWithTime : undefined;
  if (typeof taskId !== 'string' || (day === undefined && at === undefined)) {
    return null;
  }
  if (getTask(state, taskId) === undefined) {
    return state;
  }
  // Upstream would also move the task into Today; we report rather than guess.
  const targetDay = at === undefined ? day : toDayString(at);
  if (targetDay === autoPlanToday) {
    return null;
  }
  return updateTask(state, taskId, {
    deadlineDay: at === undefined ? day : undefined,
    deadlineWithTime: day === undefined ? at : undefined,
    deadlineRemindAt:
      typeof deadlineRemindAt === 'number' ? deadlineRemindAt : undefined,
  });
};

const applyDeadlineRemove = (
  state: AppState,
  payload: Record<string, unknown>,
): AppState | null => {
  const taskId = payload['taskId'];
  if (typeof taskId !== 'string') {
    return null;
  }
  if (getTask(state, taskId) === undefined) {
    return state;
  }
  return updateTask(state, taskId, {
    deadlineDay: undefined,
    deadlineWithTime: undefined,
    deadlineRemindAt: undefined,
  });
};

const applyTreeReplace = (
  state: AppState,
  key: MenuTreeKey,
  payload: Record<string, unknown>,
): AppState | null => {
  const tree = payload['tree'];
  return Array.isArray(tree) ? writeTree(state, key, tree as MenuTreeNode[]) : null;
};

const treeKeyOf = (treeType: unknown): MenuTreeKey | undefined => {
  if (treeType === 'p') {
    return 'projectTree';
  }
  return treeType === 't' ? 'tagTree' : undefined;
};

const applyFolderRename = (
  state: AppState,
  payload: Record<string, unknown>,
): AppState | null => {
  const { folderId, name } = payload;
  const key = treeKeyOf(payload['treeType']);
  if (key === undefined || typeof folderId !== 'string' || typeof name !== 'string') {
    return null;
  }
  return writeTree(state, key, renameFolder(readTree(state, key), folderId, name));
};

const applyFolderDelete = (
  state: AppState,
  payload: Record<string, unknown>,
): AppState | null => {
  const folderId = payload['folderId'];
  const key = treeKeyOf(payload['treeType']);
  if (key === undefined || typeof folderId !== 'string') {
    return null;
  }
  return writeTree(state, key, removeFolder(readTree(state, key), folderId));
};
```

- [ ] **Step 4: Verificar y commit**

Run: `npx prettier --write src tests && npm run verify`
Expected: PASS.

```bash
git add src tests && git commit -m "fix(sync): replay folder and deadline operations

Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"
```

---

### Task 5: Documentación y verificación final

**Files:**
- Modify: `README.md`

- [ ] **Step 1: Actualizar la tabla `Writing`**

Sustituir las filas de `sp_create_task` y `sp_create_project / sp_update_project` y añadir `sp_set_deadline` bajo `sp_schedule_task`:

```markdown
| `sp_create_task`                             | Title is the only requirement. Pass `parentId` to create a subtask, `deadlineDay` or `deadlineAt` for a hard deadline. |
| `sp_set_deadline`                            | `deadlineDay` or `deadlineAt`, `clear: true` to remove. Separate from the schedule.       |
| `sp_create_project` / `sp_update_project`    | Create (optionally inside an existing `folder`), rename, archive, toggle backlog.          |
```

- [ ] **Step 2: Verificación completa**

```bash
npx prettier --write README.md && npm run verify && npm run test:coverage && npm run build
```

Expected: todo en verde, cobertura sobre los umbrales (80/80/75/80) y `dist/` generado.

- [ ] **Step 3: Commit**

```bash
git add README.md && git commit -m "docs: document deadlines and project folders

Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"
```

- [ ] **Step 4: End-to-end (necesita a Dax)**

Requiere que Dax haya puesto en `.env` la app password nueva de Nextcloud. Escribe solo en la carpeta de pruebas `SP_E2E_FOLDER`.

Run: `npm run test:e2e`
Expected: PASS. Si no hay credenciales válidas, reportarlo como **no ejecutado**, no como aprobado.

- [ ] **Step 5: Revisión**

Ejecutar `differential-review` y `/code-review` sobre `git diff main...feat/deadline-folders` y resolver lo confirmado. El push, el merge y el despliegue en `dax.dev` esperan la orden de Dax.
