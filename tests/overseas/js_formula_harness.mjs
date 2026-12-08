// 프런트(frontend-html/shared/core.js)의 계산 함수를 Node에서 그대로 실행해 결과를 JSON으로
// 돌려준다. test_formula_crosscheck.py가 stdin으로 {case, input, labs}를 넣고 stdout에서 {core}를 받는다.
//
// 왜 이런 harness가 필요한가: 같은 수식이 프런트와 백엔드 두 곳에 복제돼 있고, 한 곳만 고치면
// "화면 숫자 ≠ 챗봇 숫자"가 된다. 수식을 파이썬으로 베껴 적지 않고 프런트를 실제로 실행해서
// 비교한다 — 베껴 적으면 그게 세 번째 복제본이 된다.
//
// core.js는 모듈이 아니라 브라우저 전역 스크립트(8천 줄)라 import할 수 없다. 그래서:
//   ① DOM·fetch·localStorage를 전부 받아넘기는 stub 전역에 vm으로 통째로 실행하고
//   ② 스크립트 맨 끝에 "필요한 이름만 담은 객체 리터럴"을 붙여 완료값으로 꺼낸다
//      (최상위 const/let은 globalThis의 속성이 아니라 스크립트 스코프라 이 방법밖에 없다).

import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { fileURLToPath } from "node:url";
import { refEpilogue } from "./ref_inject.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REPO = path.resolve(HERE, "../../..");  // tests/overseas/ → tests → backend → S.LSI
const CORE_JS = path.join(REPO, "frontend-html/shared/core.js");

// core.js에서 꺼내 쓸 이름. core.js가 이 중 하나를 지우거나 이름을 바꾸면 추출이 ReferenceError로
// 즉시 실패한다 — 의도된 동작이다(프런트의 수식 함수가 사라졌다는 건 대조 대상이 바뀌었다는 뜻이라
// 조용히 넘어가면 안 된다).
const CORE_EXPORTS = [
  "num", "ovL", "ovLcOf", "ovPks", "OV_LABS", "OV_EL", "OV_ELK", "OVQ",
  "ovPartEl", "ov17", "ovPct17",
];

// core.js를 실행시키기 위한 가짜 브라우저. 무슨 속성을 읽어도 "호출해도 되고 또 아무 속성이나
// 읽어도 되는" 물건을 돌려준다 — core.js가 최상위에서 addEventListener·fetch·localStorage를
// 건드리는데 거기서 터지면 그 뒤에 있는 const 선언(OV_LABS 등)에 도달하지 못한다.
function browserStub() {
  const make = () =>
    new Proxy(function () {}, {
      get: (_t, k) => (k === Symbol.toPrimitive ? () => "" : k === "length" ? 0 : make()),
      set: () => true,
      apply: () => make(),
      construct: () => make(),
      has: () => true,
    });
  const real = {
    console, Math, JSON, Date, Array, Object, String, Number, Boolean, RegExp, Error,
    Map, Set, WeakMap, Promise, Symbol, Intl, isFinite, isNaN, parseFloat, parseInt,
    encodeURIComponent, decodeURIComponent,
  };
  return new Proxy({ ...real }, {
    get: (t, k) => (k in t ? t[k] : make()),
    set: (t, k, v) => ((t[k] = v), true),
    has: () => true,
    getOwnPropertyDescriptor: (t, k) =>
      k in t
        ? Object.getOwnPropertyDescriptor(t, k)
        : { value: make(), writable: true, enumerable: true, configurable: true },
  });
}

// 기준정보(연구소 · 비용계정)를 꽂고 core.js를 돌린다 — core.js는 둘 다 서버에서 받고(그래서
// 코드에는 없다) vm 하네스에는 네트워크가 없다. 자세한 이유는 ref_inject.mjs 머리주석.
// labs를 주면 그 목록으로, 안 주면 시드 목록(ref_fixture.mjs)으로 꽂는다 — 모양은 둘 다
// GET /overseas/labs 응답(LabOut)과 같다.
function loadCore(labs) {
  const src = fs.readFileSync(CORE_JS, "utf8");
  const epilogue = `${refEpilogue(labs)}
;({ ${CORE_EXPORTS.join(", ")} })`;
  return vm.runInContext(src + epilogue, vm.createContext(browserStub()), { filename: CORE_JS });
}

const mon12 = (a) => Array.from({ length: 12 }, (_x, j) => (a && a[j] !== undefined ? a[j] : null));

// ovPartEl 결과를 묶어 "캐시"(el + rate) 모양으로 만든다. core.js의 ovPartEl은
// (pd, extra) 2인자지만 extra가 없으면 무시하므로 1인자로 부를 수 있다.
const buildCache = (impl, d, rate) => ({
  el: Object.fromEntries(Object.entries(d).map(([pk, pd]) => [pk, impl.ovPartEl(pd)])),
  rate,
});

// ---------- 대조 케이스 ----------
// 각 케이스는 고정 입력을 받아 {core}를 돌려준다. 파이썬 쪽에서 백엔드 결과와 비교한다.
const CASES = {
  // ovPartEl: 연구소가 올린 리프 값 → 손익계산서 계층 소계(labor = sal+bonus+welf 등)를 채운 맵.
  // 백엔드는 같은 일을 cost_groups.GROUP_CALC / resolve_leaves로 한다.
  part_el({ pd, keys }, core) {
    const pick = (el) => Object.fromEntries(keys.map((k) => [k, mon12(el[k])]));
    return { core: pick(core.ovPartEl(pd)) };
  },

  // ov17: 12개월 → 17칸(월 12 + 분기 4 + 연간). 백엔드 to_17과 짝이다.
  // 미등록(null)과 0을 가르는 규칙이 셋(sum·avg·avgnz) 다 달라서 모드별로 비교한다.
  to17({ months, how }, core) {
    return { core: core.ov17(months, how) };
  },

  // 집계 그룹 정의 자체(어느 행이 어느 하위를 더하는가). 백엔드 cost_groups.GROUP_CALC와 짝이다.
  group_defs(_input, core) {
    return { core: Object.fromEntries(core.OV_EL.filter((e) => e.calc).map((e) => [e.k, e.calc])) };
  },

  // 연구소 코드 → 현지통화 표. 수식이 아니라 수식이 쓰는 기준정보지만, 여기가 어긋나면 환차 분해가
  // 통째로 달라지므로(현지통화 연구소를 USD로 보면 현지→$ 단계가 사라진다) 같이 대조한다.
  // labs를 주지 않고 호출해서 "프런트에 하드코딩된 초기값"을 그대로 비교한다.
  lab_currencies(_input, core) {
    return {
      core: Object.fromEntries(core.OV_LABS.map((L) => [L.c, String(L.cur || "USD").toUpperCase()])),
    };
  },
};

function main() {
  const job = JSON.parse(fs.readFileSync(0, "utf8"));
  const fn = CASES[job.case];
  if (!fn) throw new Error(`알 수 없는 케이스: ${job.case}`);
  const core = loadCore(job.labs);

  process.stdout.write(JSON.stringify(fn(job.input || {}, core)));
}

try {
  main();
} catch (e) {
  process.stderr.write(String((e && e.stack) || e));
  process.exit(1);
}
