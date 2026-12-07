--
-- PostgreSQL database dump
--


-- Dumped from database version 16.15 (Homebrew)
-- Dumped by pg_dump version 16.15 (Homebrew)


--
-- Name: ensure_origin_scenario(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.ensure_origin_scenario() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
  -- 그 달의 원본 줄이 없으면 만든다. 그 달에 최종이 아직 없으면 원본이 최종이다.
  IF NEW.scenario_code = 'ORG' THEN
    INSERT INTO cost_scenarios (account_key, yyyymm, version_type, scenario_code, scenario_name, is_final)
    SELECT NEW.account_key, NEW.yyyymm, NEW.version_type, 'ORG', '원본',
           NOT EXISTS (SELECT 1 FROM cost_scenarios s
                        WHERE s.account_key = NEW.account_key AND s.yyyymm = NEW.yyyymm
                          AND s.version_type = NEW.version_type AND s.is_final)
    ON CONFLICT DO NOTHING;
  END IF;
  RETURN NEW;
END $$;




--
-- Name: account_progress; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.account_progress (
    id integer NOT NULL,
    account_id smallint NOT NULL,
    current_step_order smallint DEFAULT '1'::smallint NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: TABLE account_progress; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.account_progress IS '계정별 현재 진행 단계 (마지막으로 머문 단계).';


--
-- Name: COLUMN account_progress.account_id; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.account_progress.account_id IS 'accounts.id FK, 계정당 1행';


--
-- Name: COLUMN account_progress.current_step_order; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.account_progress.current_step_order IS '현재 단계 (account_steps.step_order 참조, 복합 FK로 유효 단계만 허용). 1부터 시작';


--
-- Name: COLUMN account_progress.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.account_progress.updated_at IS '마지막 갱신 시각';


--
-- Name: COLUMN account_progress.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.account_progress.created_at IS '최초 입력 시각';


--
-- Name: account_progress_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.account_progress_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: account_progress_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.account_progress_id_seq OWNED BY public.account_progress.id;


--
-- Name: account_steps; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.account_steps (
    id integer NOT NULL,
    account_id smallint NOT NULL,
    step_order smallint NOT NULL,
    tag character varying(20) NOT NULL,
    title character varying(100) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: TABLE account_steps; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.account_steps IS '계정별 편성 프로세스 단계 정의. 계정마다 단계 수·이름이 달라서 고정 컬럼이 아니라 행으로 관리한다.';


--
-- Name: COLUMN account_steps.account_id; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.account_steps.account_id IS 'accounts.id FK';


--
-- Name: COLUMN account_steps.step_order; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.account_steps.step_order IS '단계 순서 (1-based, 화면에 보이는 ''N단계''와 동일한 값)';


--
-- Name: COLUMN account_steps.tag; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.account_steps.tag IS '단계 태그 (취합/편성/검토/분석 등)';


--
-- Name: COLUMN account_steps.title; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.account_steps.title IS '단계 제목 (예: ''기초자료 업로드 · 맵핑'')';


--
-- Name: COLUMN account_steps.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.account_steps.created_at IS '최초 입력 시각';


--
-- Name: COLUMN account_steps.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.account_steps.updated_at IS '마지막 갱신 시각';


--
-- Name: account_steps_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.account_steps_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: account_steps_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.account_steps_id_seq OWNED BY public.account_steps.id;


--
-- Name: accounts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.accounts (
    id integer NOT NULL,
    key character varying(32) NOT NULL,
    name character varying(100) NOT NULL,
    status character varying(20) DEFAULT 'drafting'::character varying NOT NULL,
    memo text,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    owner character varying(60) DEFAULT ''::character varying NOT NULL,
    close_scope_kind character varying(10) DEFAULT ''::character varying NOT NULL,
    close_mapping_form character varying(60) DEFAULT ''::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: TABLE accounts; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.accounts IS '19개 비용계정 레지스트리. 전용 화면이 없는 계정은 이 테이블의 상태·메모만으로 ''준비 중'' 스텁을 보여준다.';


--
-- Name: COLUMN accounts.key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.accounts.key IS '계정 코드 (overseas, dep, outsource 등). 프론트 라우팅에 쓰임';


--
-- Name: COLUMN accounts.name; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.accounts.name IS '계정명 (한글)';


--
-- Name: COLUMN accounts.status; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.accounts.status IS '편성 진행 상태. common_codes(group_code=''ACCOUNT_STATUS'')의 code 값 (drafting|drafted|not_submitted|submitted|reviewed|rejected)';


--
-- Name: COLUMN accounts.memo; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.accounts.memo IS '비고 메모';


--
-- Name: COLUMN accounts.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.accounts.updated_at IS 'status · memo 마지막 수정 시각';


--
-- Name: COLUMN accounts.owner; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.accounts.owner IS '편성 주체(담당 조직·담당자). 전체 현황판에서 ''누가 편성하는 계정인가''를 보여주는 값이라 브라우저에 두면 사람마다 다르게 보인다. 빈 문자열이면 아직 안 정해진 것';


--
-- Name: COLUMN accounts.close_scope_kind; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.accounts.close_scope_kind IS '실적결산 2단계 매핑 단위: ctr(계약·과제별) | dept(부서별) | lab(연구소별). 빈 문자열이면 전표매핑을 하지 않는 계정';


--
-- Name: COLUMN accounts.close_mapping_form; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.accounts.close_mapping_form IS '매핑 양식 표시 이름("연구소별 (과제코드 → 연구소)"). 1단계 계정별 요약 표의 한 열';


--
-- Name: COLUMN accounts.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.accounts.created_at IS '최초 입력 시각';


--
-- Name: accounts_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.accounts_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: accounts_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.accounts_id_seq OWNED BY public.accounts.id;


--
-- Name: anomaly_rule_logs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.anomaly_rule_logs (
    id integer NOT NULL,
    rule_key character varying(20) NOT NULL,
    before jsonb,
    after jsonb,
    source character varying(10) DEFAULT 'screen'::character varying NOT NULL,
    note character varying(200) DEFAULT ''::character varying NOT NULL,
    changed_at timestamp with time zone DEFAULT now() NOT NULL,
    account_key character varying(30) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: TABLE anomaly_rule_logs; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.anomaly_rule_logs IS '이상 감지 기준 변경 이력(before/after + 누가 어떤 경로로 바꿨는지).';


--
-- Name: COLUMN anomaly_rule_logs.rule_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.anomaly_rule_logs.rule_key IS '바뀐 기준 키(anomaly_rules.rule_key)';


--
-- Name: COLUMN anomaly_rule_logs.before; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.anomaly_rule_logs.before IS '바뀌기 전 값(enabled·pct·amount·ratio)';


--
-- Name: COLUMN anomaly_rule_logs.after; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.anomaly_rule_logs.after IS '바뀐 뒤 값';


--
-- Name: COLUMN anomaly_rule_logs.source; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.anomaly_rule_logs.source IS 'chat(챗봇) | screen(화면) | reset(기본값 복구)';


--
-- Name: COLUMN anomaly_rule_logs.note; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.anomaly_rule_logs.note IS '무슨 말로 바꿨는지(예: 챗봇 요청 "50% 넘는것만 알려줘")';


--
-- Name: COLUMN anomaly_rule_logs.changed_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.anomaly_rule_logs.changed_at IS '바꾼 시각';


--
-- Name: COLUMN anomaly_rule_logs.account_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.anomaly_rule_logs.account_key IS '비용계정 키(accounts.key). 이 테이블은 전 계정 공용이라 계정을 명시해야 한다 — 기본값을 두지 않는 이유는 새 계정이 ''overseas''를 조용히 물려받는 것을 막기 위함이다';


--
-- Name: COLUMN anomaly_rule_logs.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.anomaly_rule_logs.created_at IS '최초 입력 시각';


--
-- Name: COLUMN anomaly_rule_logs.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.anomaly_rule_logs.updated_at IS '마지막 갱신 시각';


--
-- Name: anomaly_rule_logs_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.anomaly_rule_logs_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: anomaly_rule_logs_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.anomaly_rule_logs_id_seq OWNED BY public.anomaly_rule_logs.id;


--
-- Name: anomaly_rules; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.anomaly_rules (
    id integer NOT NULL,
    rule_key character varying(20) NOT NULL,
    enabled boolean DEFAULT true NOT NULL,
    pct numeric(6,2),
    amount numeric(14,2),
    ratio numeric(10,2),
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    account_key character varying(30) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: TABLE anomaly_rules; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.anomaly_rules IS '이상 감지 기준(급변·합계 불일치·사유 누락·단위 의심). 금액 단위는 K$. 행이 없으면 app/core/anomaly.py의 기본값으로 동작한다.';


--
-- Name: COLUMN anomaly_rules.rule_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.anomaly_rules.rule_key IS 'jump(급변) | sum_mismatch(합계 불일치) | missing_reason(사유 누락) | unit_suspect(단위 의심)';


--
-- Name: COLUMN anomaly_rules.enabled; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.anomaly_rules.enabled IS '사용 여부. false면 그 기준은 검사하지 않는다';


--
-- Name: COLUMN anomaly_rules.pct; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.anomaly_rules.pct IS '비율 기준(%). 급변만 쓴다';


--
-- Name: COLUMN anomaly_rules.amount; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.anomaly_rules.amount IS '금액 기준(K$). 급변=변동액 하한, 합계 불일치=허용 오차, 단위 의심=절대값 상한';


--
-- Name: COLUMN anomaly_rules.ratio; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.anomaly_rules.ratio IS '배수 기준. 단위 의심만 쓴다(전 버전 대비 N배·1/N)';


--
-- Name: COLUMN anomaly_rules.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.anomaly_rules.updated_at IS '마지막으로 바꾼 시각';


--
-- Name: COLUMN anomaly_rules.account_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.anomaly_rules.account_key IS '비용계정 키(accounts.key). 이 테이블은 전 계정 공용이라 계정을 명시해야 한다 — 기본값을 두지 않는 이유는 새 계정이 ''overseas''를 조용히 물려받는 것을 막기 위함이다';


--
-- Name: COLUMN anomaly_rules.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.anomaly_rules.created_at IS '최초 입력 시각';


--
-- Name: anomaly_rules_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.anomaly_rules_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: anomaly_rules_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.anomaly_rules_id_seq OWNED BY public.anomaly_rules.id;


--
-- Name: carry_defs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.carry_defs (
    id integer NOT NULL,
    kind character varying(3) NOT NULL,
    def_key character varying(100) NOT NULL,
    label character varying(100) DEFAULT ''::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    account_key character varying(30) NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_overseas_carry_defs_kind CHECK (((kind)::text = ANY ((ARRAY['row'::character varying, 'col'::character varying])::text[])))
);


--
-- Name: TABLE carry_defs; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.carry_defs IS '다음 버전에도 유지하기로 승인한 집계 파생 행·열. 새 버전을 열 때 이 정의만 복제한다.';


--
-- Name: COLUMN carry_defs.kind; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.carry_defs.kind IS 'row(파생 행) | col(파생 열)';


--
-- Name: COLUMN carry_defs.def_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.carry_defs.def_key IS '파생 행이면 row_key, 파생 열이면 label';


--
-- Name: COLUMN carry_defs.label; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.carry_defs.label IS '사람이 읽을 이름(어떤 지표를 유지 중인지 보여줄 때)';


--
-- Name: COLUMN carry_defs.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.carry_defs.created_at IS '승인한 시각';


--
-- Name: COLUMN carry_defs.account_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.carry_defs.account_key IS '비용계정 키(accounts.key). 이 테이블은 전 계정 공용이라 계정을 명시해야 한다 — 기본값을 두지 않는 이유는 새 계정이 ''overseas''를 조용히 물려받는 것을 막기 위함이다';


--
-- Name: COLUMN carry_defs.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.carry_defs.updated_at IS '마지막 갱신 시각';


--
-- Name: carry_defs_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.carry_defs_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: carry_defs_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.carry_defs_id_seq OWNED BY public.carry_defs.id;


--
-- Name: close_account_criteria; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.close_account_criteria (
    id integer NOT NULL,
    account_key character varying(32) NOT NULL,
    group_no smallint DEFAULT '0'::smallint NOT NULL,
    seq smallint DEFAULT '0'::smallint NOT NULL,
    voucher_field character varying(20) NOT NULL,
    match_op character varying(12) DEFAULT 'equals'::character varying NOT NULL,
    negate boolean DEFAULT false NOT NULL,
    match_values jsonb DEFAULT '[]'::jsonb NOT NULL,
    ref_table character varying(12) DEFAULT ''::character varying NOT NULL,
    ref_filter_col character varying(20) DEFAULT ''::character varying NOT NULL,
    ref_filter_text character varying(100) DEFAULT ''::character varying NOT NULL,
    ref_filter_op character varying(12) DEFAULT ''::character varying NOT NULL,
    ref_filter_negate boolean DEFAULT false NOT NULL,
    note character varying(200) DEFAULT ''::character varying NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_close_account_criteria_match_op CHECK (((match_op)::text = ANY ((ARRAY['equals'::character varying, 'contains'::character varying])::text[]))),
    CONSTRAINT ck_close_account_criteria_order CHECK (((group_no >= 0) AND (seq >= 0))),
    CONSTRAINT ck_close_account_criteria_ref_filter_op CHECK (((ref_filter_op)::text = ANY ((ARRAY[''::character varying, 'equals'::character varying, 'contains'::character varying])::text[])))
);


--
-- Name: TABLE close_account_criteria; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.close_account_criteria IS '1단계 전표 분류 조건. group_no가 같으면 AND, 다르면 OR. 부정은 값 목록 전체에 한 번 적용된다';


--
-- Name: COLUMN close_account_criteria.account_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_account_criteria.account_key IS '이 조건에 맞으면 가는 계정(accounts.key)';


--
-- Name: COLUMN close_account_criteria.group_no; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_account_criteria.group_no IS '조건 번호. **같은 번호끼리 AND, 다른 번호끼리 OR**';


--
-- Name: COLUMN close_account_criteria.seq; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_account_criteria.seq IS '조건 안 줄 순서';


--
-- Name: COLUMN close_account_criteria.voucher_field; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_account_criteria.voucher_field IS '맞댈 전표 열 — close_vouchers의 컬럼명(화면 약어가 아니다)';


--
-- Name: COLUMN close_account_criteria.match_op; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_account_criteria.match_op IS '비교 방식: equals | contains | starts_with';


--
-- Name: COLUMN close_account_criteria.negate; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_account_criteria.negate IS 'True면 뜻이 뒤집힌다. 3종 × 이 플래그 = 화면 연산자 6종';


--
-- Name: COLUMN close_account_criteria.match_values; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_account_criteria.match_values IS '맞댈 값 목록. 긍정은 하나라도 맞으면 참(OR), 부정은 전부 아니어야 참(드모르간)';


--
-- Name: COLUMN close_account_criteria.ref_table; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_account_criteria.ref_table IS '값을 골라온 기준정보 표(acct|dept|prod|osDrop). 빈 문자열이면 직접 입력. 매칭에는 안 쓰는 출처 기록';


--
-- Name: COLUMN close_account_criteria.ref_filter_col; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_account_criteria.ref_filter_col IS '기준정보에서 행을 거른 컬럼';


--
-- Name: COLUMN close_account_criteria.ref_filter_text; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_account_criteria.ref_filter_text IS '거를 때 쓴 글자';


--
-- Name: COLUMN close_account_criteria.ref_filter_op; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_account_criteria.ref_filter_op IS '거를 때 쓴 비교 방식';


--
-- Name: COLUMN close_account_criteria.note; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_account_criteria.note IS '조건 설명';


--
-- Name: COLUMN close_account_criteria.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_account_criteria.created_at IS '최초 입력 시각';


--
-- Name: close_account_criteria_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.close_account_criteria_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: close_account_criteria_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.close_account_criteria_id_seq OWNED BY public.close_account_criteria.id;


--
-- Name: close_account_stages; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.close_account_stages (
    id integer NOT NULL,
    account_key character varying(32) NOT NULL,
    mapping_done boolean DEFAULT false NOT NULL,
    first_done_at timestamp with time zone,
    note character varying(200) DEFAULT ''::character varying NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    first_locked boolean DEFAULT false NOT NULL,
    first_locked_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    yyyymm integer NOT NULL,
    CONSTRAINT ck_close_account_stages_yyyymm_format CHECK (((((yyyymm / 100) >= 2000) AND ((yyyymm / 100) <= 2999)) AND (((yyyymm % 100) >= 1) AND ((yyyymm % 100) <= 12))))
);


--
-- Name: TABLE close_account_stages; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.close_account_stages IS '계정별 결산 전표매핑 상태. 해외연구소는 여기서 ''1차 완료''까지만 하고 계정 완료는 실적 시뮬레이션 [확정]으로만 된다(versions 쪽과 다른 층).';


--
-- Name: COLUMN close_account_stages.account_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_account_stages.account_key IS '계정 key';


--
-- Name: COLUMN close_account_stages.mapping_done; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_account_stages.mapping_done IS '전표 매핑을 끝냈는지. 해외연구소는 이게 곧 ''1차 완료''다';


--
-- Name: COLUMN close_account_stages.first_done_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_account_stages.first_done_at IS '매핑 완료(해외연구소는 1차 완료) 시각. 되돌리면 NULL로 지운다';


--
-- Name: COLUMN close_account_stages.note; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_account_stages.note IS '완료 당시 메모(미매핑 n건 남김 등)';


--
-- Name: COLUMN close_account_stages.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_account_stages.updated_at IS '마지막으로 고친 시각';


--
-- Name: COLUMN close_account_stages.first_locked; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_account_stages.first_locked IS 'True면 [1차 고정] — 1차 값·사유 쓰기를 거부한다(해제해야 수정 가능). versions.status와 무관하다: 1차 고정과 버전 확정은 다른 층의 결정이라 1차를 고정해도 버전은 작성중 그대로다(2차 작업이 남아 있다)';


--
-- Name: COLUMN close_account_stages.first_locked_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_account_stages.first_locked_at IS '[1차 고정]을 누른 시각. 해제하면 NULL로 지운다';


--
-- Name: COLUMN close_account_stages.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_account_stages.created_at IS '최초 입력 시각';


--
-- Name: COLUMN close_account_stages.yyyymm; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_account_stages.yyyymm IS '결산 대상 연월 YYYYMM 6자리 정수 (예: 202609)';


--
-- Name: close_account_stages_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.close_account_stages_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: close_account_stages_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.close_account_stages_id_seq OWNED BY public.close_account_stages.id;


--
-- Name: close_match_rules; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.close_match_rules (
    id integer NOT NULL,
    account_key character varying(32) NOT NULL,
    match_field character varying(12) NOT NULL,
    match_value character varying(100) NOT NULL,
    scope_key character varying(50) DEFAULT ''::character varying NOT NULL,
    excluded boolean DEFAULT false NOT NULL,
    hit_count smallint DEFAULT '0'::smallint NOT NULL,
    note character varying(200) DEFAULT ''::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    match_op character varying(12) DEFAULT ''::character varying NOT NULL,
    rejected boolean DEFAULT false NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_close_match_rules_match_field CHECK (((match_field)::text = ANY ((ARRAY['vendor'::character varying, 'text'::character varying, 'cost_center'::character varying, 'project'::character varying, 'assignment'::character varying])::text[]))),
    CONSTRAINT ck_close_match_rules_match_op CHECK (((match_op)::text = ANY ((ARRAY[''::character varying, 'equals'::character varying, 'contains'::character varying, 'starts_with'::character varying])::text[])))
);


--
-- Name: TABLE close_match_rules; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.close_match_rules IS '담당자가 승인한 전표→편성항목 매칭 규칙. 반복 수정을 감지해 물어보고, 승인한 것만 남겨 다음 달부터 자동 적용한다(승인 없이 자동 생성하지 않는다).';


--
-- Name: COLUMN close_match_rules.account_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_match_rules.account_key IS '이 규칙이 적용되는 계정 key(overseas 등)';


--
-- Name: COLUMN close_match_rules.match_field; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_match_rules.match_field IS '무엇으로 거는지: vendor(거래처) | text(적요) | cost_center(코스트센터) | project(과제코드) | assignment(ERP 지정 필드)';


--
-- Name: COLUMN close_match_rules.match_value; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_match_rules.match_value IS '비교할 값';


--
-- Name: COLUMN close_match_rules.scope_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_match_rules.scope_key IS '붙일 곳(연구소 pk 등). excluded가 True면 빈 문자열';


--
-- Name: COLUMN close_match_rules.excluded; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_match_rules.excluded IS 'True면 ''이 조건은 제외한다''는 규칙';


--
-- Name: COLUMN close_match_rules.hit_count; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_match_rules.hit_count IS '규칙을 만들게 한 반복 수정 횟수(화면에 ''3번 같은 수정''으로 보여준다)';


--
-- Name: COLUMN close_match_rules.note; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_match_rules.note IS '규칙 설명. 나중에 왜 만든 규칙인지 알아보려면 필요하다';


--
-- Name: COLUMN close_match_rules.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_match_rules.created_at IS '승인한 시각';


--
-- Name: COLUMN close_match_rules.match_op; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_match_rules.match_op IS '비교 방법: equals(같음) | contains(포함) | starts_with(~로 시작). 빈 문자열이면 필드별 기본값(text는 contains, 나머지는 equals) — 이 컬럼이 생기기 전 규칙이 그 동작이라 빈 값을 그대로 두고 해석한다(일괄 백필하면 기존 적요 규칙이 ''같음''으로 바뀌어 다 어긋난다)';


--
-- Name: COLUMN close_match_rules.rejected; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_match_rules.rejected IS 'True면 담당자가 이 규칙 제안에 [닫기]를 눌렀다는 뜻 — 규칙으로 쓰지 않고(매칭에서 건너뛴다) 같은 제안을 다시 띄우지 않기 위해 남긴다. row_aliases의 target_kind=''distinct''와 같은 이유다: ''아니다''도 사람이 판단한 결과라 안 남기면 매달 다시 묻는다';


--
-- Name: COLUMN close_match_rules.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_match_rules.updated_at IS '마지막 갱신 시각';


--
-- Name: close_match_rules_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.close_match_rules_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: close_match_rules_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.close_match_rules_id_seq OWNED BY public.close_match_rules.id;


--
-- Name: close_voucher_maps; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.close_voucher_maps (
    id integer NOT NULL,
    voucher_no character varying(20) NOT NULL,
    line_no smallint DEFAULT '1'::smallint NOT NULL,
    account_key character varying(32) DEFAULT ''::character varying NOT NULL,
    scope_key character varying(50) DEFAULT ''::character varying NOT NULL,
    decided_by character varying(4) DEFAULT 'ai'::character varying NOT NULL,
    confidence character varying(4) DEFAULT ''::character varying NOT NULL,
    reason character varying(200) DEFAULT ''::character varying NOT NULL,
    excluded boolean DEFAULT false NOT NULL,
    exclude_reason character varying(200) DEFAULT ''::character varying NOT NULL,
    transferred_to character varying(32) DEFAULT ''::character varying NOT NULL,
    transferred_from character varying(32) DEFAULT ''::character varying NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    yyyymm integer NOT NULL,
    CONSTRAINT ck_close_voucher_maps_confidence CHECK (((confidence)::text = ANY ((ARRAY['high'::character varying, 'mid'::character varying, 'low'::character varying, ''::character varying])::text[]))),
    CONSTRAINT ck_close_voucher_maps_decided_by CHECK (((decided_by)::text = ANY ((ARRAY['ai'::character varying, 'rule'::character varying, 'user'::character varying])::text[]))),
    CONSTRAINT ck_close_voucher_maps_excluded_no_scope CHECK ((NOT (excluded AND ((scope_key)::text <> ''::text)))),
    CONSTRAINT ck_close_voucher_maps_yyyymm_format CHECK (((((yyyymm / 100) >= 2000) AND ((yyyymm / 100) <= 2999)) AND (((yyyymm % 100) >= 1) AND ((yyyymm % 100) <= 12))))
);


--
-- Name: TABLE close_voucher_maps; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.close_voucher_maps IS '전표 한 줄의 매핑 판단(붙일 곳·제외·이관). 전표와 테이블을 갈라 ERP 재수신에도 담당자 수정이 살아남게 한다 — 키가 전표 id가 아니라 (연월·전표번호·라인)이다.';


--
-- Name: COLUMN close_voucher_maps.voucher_no; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_voucher_maps.voucher_no IS 'ERP 전표번호(close_vouchers와 같은 값, FK는 아니다)';


--
-- Name: COLUMN close_voucher_maps.line_no; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_voucher_maps.line_no IS '전표 라인 번호';


--
-- Name: COLUMN close_voucher_maps.account_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_voucher_maps.account_key IS '이 매핑이 속한 계정 key(이관 후에는 받은 계정)';


--
-- Name: COLUMN close_voucher_maps.scope_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_voucher_maps.scope_key IS '붙일 곳. 해외연구소는 overseas_labs.pk("SARC:CPU"), 부서별 계정은 코스트센터. 빈 문자열이면 미매핑';


--
-- Name: COLUMN close_voucher_maps.decided_by; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_voucher_maps.decided_by IS 'ai(AI 1차) | rule(승인된 규칙 자동 적용) | user(담당자 직접)';


--
-- Name: COLUMN close_voucher_maps.confidence; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_voucher_maps.confidence IS 'AI 신뢰도 high|mid|low. 담당자가 고른 뒤에는 빈 문자열(신뢰도 개념이 없다)';


--
-- Name: COLUMN close_voucher_maps.reason; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_voucher_maps.reason IS '판단 근거 한 줄(화면 ''AI 추천 · 근거'' 칸)';


--
-- Name: COLUMN close_voucher_maps.excluded; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_voucher_maps.excluded IS '제외 여부. True면 어느 연구소에도 붙지 않지만 제외분 합계로는 보여준다';


--
-- Name: COLUMN close_voucher_maps.exclude_reason; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_voucher_maps.exclude_reason IS '제외 사유(NRE 공용 · 적요에 CP 없음 등)';


--
-- Name: COLUMN close_voucher_maps.transferred_to; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_voucher_maps.transferred_to IS '이관 보낸 대상 계정 key. 채워져 있으면 이 계정 집계에서 빠진다';


--
-- Name: COLUMN close_voucher_maps.transferred_from; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_voucher_maps.transferred_from IS '이관 받은 원래 계정 key. 채워져 있으면 ''이관 받음''으로 표시한다';


--
-- Name: COLUMN close_voucher_maps.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_voucher_maps.updated_at IS '마지막으로 고친 시각';


--
-- Name: COLUMN close_voucher_maps.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_voucher_maps.created_at IS '최초 입력 시각';


--
-- Name: COLUMN close_voucher_maps.yyyymm; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_voucher_maps.yyyymm IS '결산 대상 연월 YYYYMM 6자리 정수 (예: 202609)';


--
-- Name: close_voucher_maps_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.close_voucher_maps_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: close_voucher_maps_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.close_voucher_maps_id_seq OWNED BY public.close_voucher_maps.id;


--
-- Name: close_vouchers; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.close_vouchers (
    id integer NOT NULL,
    voucher_no character varying(20) NOT NULL,
    line_no smallint DEFAULT '1'::smallint NOT NULL,
    posted_on date,
    account_code character varying(20) DEFAULT ''::character varying NOT NULL,
    account_name character varying(100) DEFAULT ''::character varying NOT NULL,
    cost_center character varying(20) DEFAULT ''::character varying NOT NULL,
    cost_center_name character varying(100) DEFAULT ''::character varying NOT NULL,
    project_code character varying(40) DEFAULT ''::character varying NOT NULL,
    vendor character varying(100) DEFAULT ''::character varying NOT NULL,
    text text DEFAULT ''::text NOT NULL,
    currency character varying(3) DEFAULT 'KRW'::character varying NOT NULL,
    fc_amount numeric(18,2) DEFAULT '0'::numeric NOT NULL,
    krw_amount numeric(18,0) DEFAULT '0'::numeric NOT NULL,
    ref_no character varying(40) DEFAULT ''::character varying NOT NULL,
    account_key character varying(32) DEFAULT ''::character varying NOT NULL,
    classify_by character varying(10) DEFAULT ''::character varying NOT NULL,
    classify_note character varying(200) DEFAULT ''::character varying NOT NULL,
    source_file character varying(255) DEFAULT ''::character varying NOT NULL,
    received_at timestamp with time zone DEFAULT now() NOT NULL,
    assignment character varying(60) DEFAULT ''::character varying NOT NULL,
    samsung_doc_no character varying(40) DEFAULT ''::character varying NOT NULL,
    business character varying(20) DEFAULT ''::character varying NOT NULL,
    doc_type character varying(10) DEFAULT ''::character varying NOT NULL,
    job_category character varying(20) DEFAULT ''::character varying NOT NULL,
    local_currency character varying(3) DEFAULT ''::character varying NOT NULL,
    user_name character varying(60) DEFAULT ''::character varying NOT NULL,
    functional_area character varying(10) DEFAULT ''::character varying NOT NULL,
    customer character varying(100) DEFAULT ''::character varying NOT NULL,
    ver character varying(10) DEFAULT ''::character varying NOT NULL,
    doc_date date,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    yyyymm integer NOT NULL,
    CONSTRAINT ck_close_vouchers_yyyymm_format CHECK (((((yyyymm / 100) >= 2000) AND ((yyyymm / 100) <= 2999)) AND (((yyyymm % 100) >= 1) AND ((yyyymm % 100) <= 12))))
);


--
-- Name: TABLE close_vouchers; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.close_vouchers IS '실적결산 ERP 전표 라인(연월×전표번호×라인). 받은 값은 고치지 않고, 분류 결과(account_key)만 채운다. 매핑 판단은 close_voucher_maps에 따로 둔다.';


--
-- Name: COLUMN close_vouchers.voucher_no; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_vouchers.voucher_no IS 'ERP 전표번호';


--
-- Name: COLUMN close_vouchers.line_no; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_vouchers.line_no IS '전표 안의 라인 번호(한 전표가 여러 줄로 온다)';


--
-- Name: COLUMN close_vouchers.posted_on; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_vouchers.posted_on IS '전기일. 결산 귀속월과 다를 수 있어 따로 담는다';


--
-- Name: COLUMN close_vouchers.account_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_vouchers.account_code IS 'ERP 비용계정 코드(53840100 등)';


--
-- Name: COLUMN close_vouchers.account_name; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_vouchers.account_name IS 'ERP 비용계정명';


--
-- Name: COLUMN close_vouchers.cost_center; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_vouchers.cost_center IS '코스트센터(부서코드)';


--
-- Name: COLUMN close_vouchers.cost_center_name; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_vouchers.cost_center_name IS '부서명';


--
-- Name: COLUMN close_vouchers.project_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_vouchers.project_code IS '과제코드(WBS). 해외연구소 전표는 이 단위로 떨어져서 연구소 매핑의 주 단서다';


--
-- Name: COLUMN close_vouchers.vendor; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_vouchers.vendor IS '거래처명. AI 매칭의 가장 강한 단서';


--
-- Name: COLUMN close_vouchers.text; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_vouchers.text IS '적요. 연구소 이름·CP 표시가 여기만 있는 전표가 있다';


--
-- Name: COLUMN close_vouchers.currency; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_vouchers.currency IS '거래 통화';


--
-- Name: COLUMN close_vouchers.fc_amount; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_vouchers.fc_amount IS '거래통화 금액(원본)';


--
-- Name: COLUMN close_vouchers.krw_amount; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_vouchers.krw_amount IS '원화 금액(원본). 집계·다운로드가 쓰는 값';


--
-- Name: COLUMN close_vouchers.ref_no; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_vouchers.ref_no IS '품의번호';


--
-- Name: COLUMN close_vouchers.account_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_vouchers.account_key IS '자동 분류된 19개 계정 key(overseas 등). 빈 문자열이면 미분류';


--
-- Name: COLUMN close_vouchers.classify_by; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_vouchers.classify_by IS '분류 근거: rule(부서코드+비용계정 기준정보) | account(비용계정만) | user(직접 지정)';


--
-- Name: COLUMN close_vouchers.classify_note; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_vouchers.classify_note IS '분류 근거 설명(화면에 그대로 보여준다)';


--
-- Name: COLUMN close_vouchers.source_file; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_vouchers.source_file IS '업로드 파일명. ERP I/F로 받으면 ''ERP I/F''';


--
-- Name: COLUMN close_vouchers.received_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_vouchers.received_at IS '이 전표를 받은 시각(재수신하면 갱신된다)';


--
-- Name: COLUMN close_vouchers.assignment; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_vouchers.assignment IS 'ERP 지정(Assignment) 필드. 연구소·CP 구분을 여기에만 적어 보내는 전표가 있어 매칭 규칙의 단서로 쓴다(close_match_rules.match_field="assignment"). ERP가 안 주면 빈 문자열';


--
-- Name: COLUMN close_vouchers.samsung_doc_no; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_vouchers.samsung_doc_no IS 'Samsung Document Number';


--
-- Name: COLUMN close_vouchers.business; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_vouchers.business IS 'Business(GE01 등)';


--
-- Name: COLUMN close_vouchers.doc_type; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_vouchers.doc_type IS 'Document type(BN 등)';


--
-- Name: COLUMN close_vouchers.job_category; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_vouchers.job_category IS 'Job Category(AAA 등)';


--
-- Name: COLUMN close_vouchers.local_currency; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_vouchers.local_currency IS 'Local Currency(보통 KRW)';


--
-- Name: COLUMN close_vouchers.user_name; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_vouchers.user_name IS 'User Name(전표 입력자)';


--
-- Name: COLUMN close_vouchers.functional_area; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_vouchers.functional_area IS 'Functional Area(6000 등)';


--
-- Name: COLUMN close_vouchers.customer; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_vouchers.customer IS 'Customer(거래처와 별개 칸)';


--
-- Name: COLUMN close_vouchers.ver; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_vouchers.ver IS 'Ver';


--
-- Name: COLUMN close_vouchers.doc_date; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_vouchers.doc_date IS 'Document Date. 전기일(posted_on)과 다를 수 있다';


--
-- Name: COLUMN close_vouchers.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_vouchers.created_at IS '최초 입력 시각';


--
-- Name: COLUMN close_vouchers.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_vouchers.updated_at IS '마지막 갱신 시각';


--
-- Name: COLUMN close_vouchers.yyyymm; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.close_vouchers.yyyymm IS '결산 대상 연월 YYYYMM 6자리 정수 (예: 202609). 전기일이 아니라 결산 귀속 연월';


--
-- Name: close_vouchers_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.close_vouchers_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: close_vouchers_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.close_vouchers_id_seq OWNED BY public.close_vouchers.id;


--
-- Name: common_code_groups; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.common_code_groups (
    group_code character varying(40) NOT NULL,
    name character varying(100) NOT NULL,
    description text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: TABLE common_code_groups; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.common_code_groups IS '공통코드 그룹 레지스트리. common_codes.group_code가 FK로 참조한다.';


--
-- Name: COLUMN common_code_groups.group_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.common_code_groups.group_code IS '그룹코드 ("ACCOUNT_STATUS", "VERSION_STATUS", "OVERSEAS_CATEGORY", ...)';


--
-- Name: COLUMN common_code_groups.name; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.common_code_groups.name IS '그룹명 (한글)';


--
-- Name: COLUMN common_code_groups.description; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.common_code_groups.description IS '설명';


--
-- Name: COLUMN common_code_groups.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.common_code_groups.created_at IS '최초 입력 시각';


--
-- Name: COLUMN common_code_groups.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.common_code_groups.updated_at IS '마지막 갱신 시각';


--
-- Name: common_codes; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.common_codes (
    id integer NOT NULL,
    group_code character varying(40) NOT NULL,
    code character varying(40) NOT NULL,
    name character varying(100) NOT NULL,
    parent_code character varying(40),
    sort_order smallint NOT NULL,
    is_active boolean NOT NULL,
    description text,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: TABLE common_codes; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.common_codes IS '전사 공통코드(코드그룹×코드값). 계정 상태·버전 상태·해외연구소 비용항목·시트 종류 등.';


--
-- Name: COLUMN common_codes.group_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.common_codes.group_code IS '코드그룹 ("ACCOUNT_STATUS", "VERSION_STATUS", "OVERSEAS_CATEGORY", ...)';


--
-- Name: COLUMN common_codes.code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.common_codes.code IS '코드값';


--
-- Name: COLUMN common_codes.name; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.common_codes.name IS '코드명(한글)';


--
-- Name: COLUMN common_codes.parent_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.common_codes.parent_code IS '같은 group_code 내 상위 코드(계층 구조용)';


--
-- Name: COLUMN common_codes.sort_order; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.common_codes.sort_order IS '표시 순서';


--
-- Name: COLUMN common_codes.is_active; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.common_codes.is_active IS '사용 여부';


--
-- Name: COLUMN common_codes.description; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.common_codes.description IS '설명';


--
-- Name: COLUMN common_codes.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.common_codes.updated_at IS '마지막 갱신 시각';


--
-- Name: COLUMN common_codes.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.common_codes.created_at IS '최초 등록 시각';


--
-- Name: common_codes_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.common_codes_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: common_codes_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.common_codes_id_seq OWNED BY public.common_codes.id;


--
-- Name: cost_adjustments; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.cost_adjustments (
    id integer NOT NULL,
    account_key character varying(32) NOT NULL,
    scope_code character varying(40) NOT NULL,
    category_code character varying(40) NOT NULL,
    yyyymm integer NOT NULL,
    version_type character varying(10) NOT NULL,
    scenario_code character varying(10) NOT NULL,
    year smallint NOT NULL,
    month smallint NOT NULL,
    amount numeric(14,2) NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_cost_adjustments_month CHECK (((month >= 1) AND (month <= 12))),
    CONSTRAINT ck_cost_adjustments_scenario_code CHECK (((scenario_code)::text ~ '^(ORG|SV(0[1-9]|[1-9][0-9]))$'::text)),
    CONSTRAINT ck_cost_adjustments_version_type CHECK (((version_type)::text = ANY ((ARRAY['forecast'::character varying, 'actual'::character varying])::text[]))),
    CONSTRAINT ck_cost_adjustments_yyyymm_format CHECK (((((yyyymm / 100) >= 2000) AND ((yyyymm / 100) <= 2999)) AND (((yyyymm % 100) >= 1) AND ((yyyymm % 100) <= 12))))
);


--
-- Name: TABLE cost_adjustments; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.cost_adjustments IS '편성표 조정값(최종 = 원본 + 조정). 계정×범위×비용항목×기준연월×속보/실적×버전×월. 19개 계정 공용.';


--
-- Name: COLUMN cost_adjustments.account_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_adjustments.account_key IS 'accounts.key';


--
-- Name: COLUMN cost_adjustments.scope_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_adjustments.scope_code IS 'cost_entries.scope_code와 같은 값(해외연구소는 연구소 pk)';


--
-- Name: COLUMN cost_adjustments.category_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_adjustments.category_code IS 'cost_entries.category_code와 같은 값(추가 행은 행 키)';


--
-- Name: COLUMN cost_adjustments.yyyymm; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_adjustments.yyyymm IS '편성 기준 연월 YYYYMM 6자리 정수';


--
-- Name: COLUMN cost_adjustments.version_type; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_adjustments.version_type IS 'forecast(속보) | actual(실적)';


--
-- Name: COLUMN cost_adjustments.scenario_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_adjustments.scenario_code IS 'A(원본) | B · C …(버전) — cost_entries.scenario_code';


--
-- Name: COLUMN cost_adjustments.year; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_adjustments.year IS '이 조정이 속한 연도';


--
-- Name: COLUMN cost_adjustments.month; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_adjustments.month IS '월(1~12)';


--
-- Name: COLUMN cost_adjustments.amount; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_adjustments.amount IS '조정값(저장 단위 $). 최종 = 원본 − 이 값';


--
-- Name: COLUMN cost_adjustments.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_adjustments.updated_at IS '마지막 갱신 시각';


--
-- Name: COLUMN cost_adjustments.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_adjustments.created_at IS '최초 입력 시각';


--
-- Name: cost_adjustments_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.cost_adjustments_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: cost_adjustments_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.cost_adjustments_id_seq OWNED BY public.cost_adjustments.id;


--
-- Name: cost_entries; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.cost_entries (
    id integer NOT NULL,
    yyyymm integer NOT NULL,
    account_key character varying(32) NOT NULL,
    scope_code character varying(40) NOT NULL,
    version_type character varying(10) NOT NULL,
    category_code character varying(40) NOT NULL,
    label character varying(100),
    label_en character varying(100),
    anchor_key character varying(40),
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    is_derived boolean DEFAULT false NOT NULL,
    formula jsonb,
    memo text,
    scenario_code character varying(10) DEFAULT 'ORG'::character varying NOT NULL,
    CONSTRAINT ck_cost_entries_scenario_code CHECK (((scenario_code)::text ~ '^(ORG|SV(0[1-9]|[1-9][0-9]))$'::text)),
    CONSTRAINT ck_cost_entries_version_type CHECK (((version_type)::text = ANY ((ARRAY['forecast'::character varying, 'actual'::character varying])::text[]))),
    CONSTRAINT ck_cost_entries_yyyymm_format CHECK (((((yyyymm / 100) >= 2000) AND ((yyyymm / 100) <= 2999)) AND (((yyyymm % 100) >= 1) AND ((yyyymm % 100) <= 12))))
);


--
-- Name: TABLE cost_entries; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.cost_entries IS '계정×행×비용항목×편성시점 헤더. 실제 월별 금액은 cost_entry_details 참조. 19개 계정이 공유.';


--
-- Name: COLUMN cost_entries.yyyymm; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_entries.yyyymm IS '편성 기준 연월 "YYYYMM" (예: "202609")';


--
-- Name: COLUMN cost_entries.account_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_entries.account_key IS 'accounts.key ("overseas", "dep", ...) — 가장 큰 분류';


--
-- Name: COLUMN cost_entries.scope_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_entries.scope_code IS '계정 안의 행 그룹 식별자 (해외연구소는 연구소 pk, 없는 계정은 상수 "ALL")';


--
-- Name: COLUMN cost_entries.version_type; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_entries.version_type IS 'forecast(속보) | actual(실적)';


--
-- Name: COLUMN cost_entries.category_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_entries.category_code IS 'scope 안의 세부 비용항목 키. 고정 enum 아닌 자유 문자열(커스텀 행은 임의 id)';


--
-- Name: COLUMN cost_entries.label; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_entries.label IS '커스텀 category_code의 표시명(한글). 고정 항목은 NULL';


--
-- Name: COLUMN cost_entries.label_en; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_entries.label_en IS '커스텀 category_code의 표시명(영문). 고정 항목은 NULL';


--
-- Name: COLUMN cost_entries.anchor_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_entries.anchor_key IS '커스텀 행을 끼워 넣을 고정 category_code 바로 뒤. NULL이면 표 맨 끝';


--
-- Name: COLUMN cost_entries.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_entries.updated_at IS '마지막 갱신 시각';


--
-- Name: COLUMN cost_entries.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_entries.created_at IS '최초 입력 시각';


--
-- Name: COLUMN cost_entries.is_derived; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_entries.is_derived IS 'True면 다른 항목에서 계산해 만든 파생 행(집계 전용). 월별 금액을 저장하지 않고 formula로 매번 계산';


--
-- Name: COLUMN cost_entries.formula; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_entries.formula IS '파생 행의 계산식 {"op":"div_elementwise","operands":["labor","hc"]}. 원시 행은 NULL';


--
-- Name: COLUMN cost_entries.memo; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_entries.memo IS '비고 (비용 표 맨 오른쪽 칸, 화면 입력 또는 업로드 파일의 비고 열). NULL이면 비고 없음. 계산에 쓰이지 않음';


--
-- Name: COLUMN cost_entries.scenario_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_entries.scenario_code IS 'A(원본 — 연구소가 올린 값) | B · C · D …(시뮬레이션 버전, 서버가 기준월 안에서 매긴다)';


--
-- Name: cost_entries_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.cost_entries_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: cost_entries_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.cost_entries_id_seq OWNED BY public.cost_entries.id;


--
-- Name: cost_entry_details; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.cost_entry_details (
    id integer NOT NULL,
    cost_entry_id integer NOT NULL,
    year smallint DEFAULT '0'::smallint NOT NULL,
    period_type character varying(10) NOT NULL,
    period smallint DEFAULT '0'::smallint NOT NULL,
    col_name character varying(100) DEFAULT ''::character varying NOT NULL,
    amount numeric(14,2) DEFAULT '0'::numeric NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    data_type character varying(10) DEFAULT 'number'::character varying NOT NULL,
    value character varying(500),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_cost_entry_details_data_type CHECK (((data_type)::text = ANY ((ARRAY['number'::character varying, 'text'::character varying])::text[]))),
    CONSTRAINT ck_cost_entry_details_period_type CHECK (((period_type)::text = ANY ((ARRAY['MONTH'::character varying, 'QUARTER'::character varying, 'YEAR'::character varying, 'CUSTOM'::character varying])::text[])))
);


--
-- Name: TABLE cost_entry_details; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.cost_entry_details IS 'cost_entries 헤더별 디테일 행(월·분기·연간·커스텀열). 분기·연간도 원본 숫자를 그대로 저장.';


--
-- Name: COLUMN cost_entry_details.cost_entry_id; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_entry_details.cost_entry_id IS 'cost_entries.id (헤더 삭제 시 디테일도 같이 삭제)';


--
-- Name: COLUMN cost_entry_details.year; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_entry_details.year IS '이 금액이 속한 연도';


--
-- Name: COLUMN cost_entry_details.period_type; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_entry_details.period_type IS 'MONTH | QUARTER | YEAR | CUSTOM';


--
-- Name: COLUMN cost_entry_details.period; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_entry_details.period IS 'MONTH:1~12, QUARTER:1~4, YEAR:0, CUSTOM:0';


--
-- Name: COLUMN cost_entry_details.col_name; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_entry_details.col_name IS 'CUSTOM일 때만 그 열의 라벨, 나머지는 ""';


--
-- Name: COLUMN cost_entry_details.amount; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_entry_details.amount IS '금액';


--
-- Name: COLUMN cost_entry_details.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_entry_details.updated_at IS '마지막 갱신 시각';


--
-- Name: COLUMN cost_entry_details.data_type; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_entry_details.data_type IS 'number | text — 읽는 쪽 분기 기준. CUSTOM 칸만 text가 될 수 있다';


--
-- Name: COLUMN cost_entry_details.value; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_entry_details.value IS 'CUSTOM 칸의 원문("0.825" · "환율 반영"). NULL이면 amount가 참값(월·분기·연간 행과 과거 저장분)';


--
-- Name: COLUMN cost_entry_details.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_entry_details.created_at IS '최초 입력 시각';


--
-- Name: cost_entry_details_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.cost_entry_details_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: cost_entry_details_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.cost_entry_details_id_seq OWNED BY public.cost_entry_details.id;


--
-- Name: cost_scenarios; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.cost_scenarios (
    account_key character varying(32) NOT NULL,
    yyyymm integer NOT NULL,
    version_type character varying(10) NOT NULL,
    scenario_code character varying(10) NOT NULL,
    scenario_name character varying(100) NOT NULL,
    is_final boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_cost_scenarios_scenario_code CHECK (((scenario_code)::text ~ '^(ORG|SV(0[1-9]|[1-9][0-9]))$'::text)),
    CONSTRAINT ck_cost_scenarios_version_type CHECK (((version_type)::text = ANY ((ARRAY['forecast'::character varying, 'actual'::character varying])::text[]))),
    CONSTRAINT ck_cost_scenarios_yyyymm_format CHECK (((((yyyymm / 100) >= 2000) AND ((yyyymm / 100) <= 2999)) AND (((yyyymm % 100) >= 1) AND ((yyyymm % 100) <= 12))))
);


--
-- Name: TABLE cost_scenarios; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.cost_scenarios IS '시나리오(원본 ORG · 시나리오 SV01…) 한 개 = 한 줄. 계정×기준연월×속보/실적마다 최종(is_final)은 하나. 값 테이블이 (account_key, yyyymm, version_type, scenario_code)로 가리킨다.';


--
-- Name: COLUMN cost_scenarios.account_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_scenarios.account_key IS 'accounts.key ("overseas" …)';


--
-- Name: COLUMN cost_scenarios.yyyymm; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_scenarios.yyyymm IS '편성 기준 연월 YYYYMM 6자리 정수 (예: 202611)';


--
-- Name: COLUMN cost_scenarios.version_type; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_scenarios.version_type IS 'forecast(속보) | actual(실적)';


--
-- Name: COLUMN cost_scenarios.scenario_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_scenarios.scenario_code IS 'ORG(원본 — 연구소가 올린 값) | SV01 · SV02 …(시나리오, 그 달 안에서 만든 순서)';


--
-- Name: COLUMN cost_scenarios.scenario_name; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_scenarios.scenario_name IS '시나리오 이름(사용자 입력). 원본은 ''원본''';


--
-- Name: COLUMN cost_scenarios.is_final; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_scenarios.is_final IS '그 달(계정·기준연월·속보/실적)의 최종 시나리오인가. 달마다 하나(uq_cost_scenarios_final). 보고·분석은 이 시나리오를 읽는다';


--
-- Name: COLUMN cost_scenarios.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_scenarios.created_at IS '최초 입력 시각';


--
-- Name: COLUMN cost_scenarios.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.cost_scenarios.updated_at IS '마지막 갱신 시각';


--
-- Name: error_logs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.error_logs (
    log_id bigint NOT NULL,
    occurred_at timestamp with time zone DEFAULT now() NOT NULL,
    http_method character varying(10),
    api_url character varying(500),
    http_status integer,
    error_code character varying(50),
    error_message character varying(1000),
    stack_trace text,
    trace_id character varying(50),
    user_id character varying(50),
    session_id character varying(100),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    client_ip character varying(45),
    user_agent character varying(500),
    params text,
    server_name character varying(100),
    response_time integer,
    process_status character varying(20) DEFAULT 'UNPROCESSED'::character varying,
    handler character varying(50),
    log_level character varying(20) NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: TABLE error_logs; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.error_logs IS 'API 서버 로그(WARNING 이상). 컬럼은 사내 표준 error_log DDL과 같은 이름·의미.';


--
-- Name: COLUMN error_logs.log_id; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.error_logs.log_id IS '로그 id';


--
-- Name: COLUMN error_logs.occurred_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.error_logs.occurred_at IS '발생 시각';


--
-- Name: COLUMN error_logs.http_method; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.error_logs.http_method IS 'HTTP 메서드';


--
-- Name: COLUMN error_logs.api_url; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.error_logs.api_url IS '요청 경로 (쿼리스트링 제외)';


--
-- Name: COLUMN error_logs.http_status; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.error_logs.http_status IS '응답 상태 코드';


--
-- Name: COLUMN error_logs.error_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.error_logs.error_code IS '예외 클래스명 (표준의 error_code 자리 — 사내 코드 체계가 생기면 그 값으로 바꾼다)';


--
-- Name: COLUMN error_logs.error_message; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.error_logs.error_message IS '예외 메시지 (1000자에서 자른다)';


--
-- Name: COLUMN error_logs.stack_trace; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.error_logs.stack_trace IS '스택트레이스. 4xx는 비어 있을 수 있다';


--
-- Name: COLUMN error_logs.trace_id; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.error_logs.trace_id IS '요청 1건을 잇는 추적 id (요청마다 생성)';


--
-- Name: COLUMN error_logs.user_id; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.error_logs.user_id IS '요청한 사용자 식별자(사번). SSO 연동 전까지는 NULL — 표준이 문자열 사번이라 users.id FK가 아니다';


--
-- Name: COLUMN error_logs.session_id; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.error_logs.session_id IS '세션 id. SSO 연동 전까지는 NULL';


--
-- Name: COLUMN error_logs.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.error_logs.created_at IS '로그 적재 시각';


--
-- Name: COLUMN error_logs.client_ip; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.error_logs.client_ip IS '클라이언트 IP (IPv6 길이까지 수용)';


--
-- Name: COLUMN error_logs.user_agent; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.error_logs.user_agent IS 'User-Agent 헤더';


--
-- Name: COLUMN error_logs.params; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.error_logs.params IS '쿼리스트링 + 요청 본문(재현에 필요). 본문을 읽을 수 없으면 쿼리스트링만 남는다';


--
-- Name: COLUMN error_logs.server_name; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.error_logs.server_name IS '처리한 서버 호스트명';


--
-- Name: COLUMN error_logs.response_time; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.error_logs.response_time IS '응답 소요 시간(ms)';


--
-- Name: COLUMN error_logs.process_status; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.error_logs.process_status IS '운영 처리 상태 (UNPROCESSED | ...)';


--
-- Name: COLUMN error_logs.handler; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.error_logs.handler IS '이 로그를 남긴 로거 이름';


--
-- Name: COLUMN error_logs.log_level; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.error_logs.log_level IS 'WARNING(거절된 4xx) | ERROR(미처리 500) | CRITICAL';


--
-- Name: COLUMN error_logs.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.error_logs.updated_at IS '마지막 갱신 시각';


--
-- Name: error_logs_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.error_logs_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: error_logs_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.error_logs_id_seq OWNED BY public.error_logs.log_id;


--
-- Name: extra_cols; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.extra_cols (
    id integer NOT NULL,
    account_key character varying(32) NOT NULL,
    scope_key character varying(40) NOT NULL,
    version_type character varying(10) NOT NULL,
    yyyymm integer NOT NULL,
    label character varying(100) NOT NULL,
    is_derived boolean DEFAULT false NOT NULL,
    formula jsonb,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    fmt character varying(16) DEFAULT 'raw'::character varying NOT NULL,
    CONSTRAINT ck_extra_cols_fmt CHECK (((fmt)::text = ANY ((ARRAY['raw'::character varying, 'pct_ratio'::character varying, 'pct_plain'::character varying])::text[]))),
    CONSTRAINT ck_extra_cols_version_type CHECK (((version_type)::text = ANY ((ARRAY['forecast'::character varying, 'actual'::character varying])::text[]))),
    CONSTRAINT ck_extra_cols_yyyymm_format CHECK (((((yyyymm / 100) >= 2000) AND ((yyyymm / 100) <= 2999)) AND (((yyyymm % 100) >= 1) AND ((yyyymm % 100) <= 12))))
);


--
-- Name: TABLE extra_cols; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.extra_cols IS '편성 그리드 추가 열(존재·이름·파생 여부). 원시 열의 칸 값은 cost_entry_details 참조.';


--
-- Name: COLUMN extra_cols.account_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.extra_cols.account_key IS 'accounts.key';


--
-- Name: COLUMN extra_cols.scope_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.extra_cols.scope_key IS '계정 안에서의 행 단위 식별자 (해외연구소는 연구소 pk)';


--
-- Name: COLUMN extra_cols.version_type; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.extra_cols.version_type IS 'forecast(속보) | actual(실적)';


--
-- Name: COLUMN extra_cols.yyyymm; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.extra_cols.yyyymm IS '편성 기준 연월 "YYYYMM" (예: "202609")';


--
-- Name: COLUMN extra_cols.label; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.extra_cols.label IS '사용자가 입력한 열 이름. 이 값 자체가 열 식별자';


--
-- Name: COLUMN extra_cols.is_derived; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.extra_cols.is_derived IS 'True면 월을 묶어 계산한 파생 열(집계 전용). 칸 값을 저장하지 않고 formula로 매번 계산';


--
-- Name: COLUMN extra_cols.formula; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.extra_cols.formula IS '파생 열의 계산식 {"op":"sum_months","months":[7,8,9]}. 원시 열은 NULL';


--
-- Name: COLUMN extra_cols.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.extra_cols.created_at IS '열 추가 시각';


--
-- Name: COLUMN extra_cols.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.extra_cols.updated_at IS '마지막 갱신 시각';


--
-- Name: COLUMN extra_cols.fmt; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.extra_cols.fmt IS '칸을 그리는 형식: raw(그대로) | pct_ratio(0.825→82.5%) | pct_plain(82.5→82.5%). 글자 값은 형식과 무관하게 원문 그대로';


--
-- Name: extra_cols_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.extra_cols_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: extra_cols_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.extra_cols_id_seq OWNED BY public.extra_cols.id;


--
-- Name: fx_applied_rates; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.fx_applied_rates (
    id integer NOT NULL,
    version_type character varying(10) NOT NULL,
    rule character varying(10) DEFAULT 'avg'::character varying NOT NULL,
    target_month smallint NOT NULL,
    currency_code character varying(3) NOT NULL,
    rate numeric(14,4),
    computed_at timestamp with time zone DEFAULT now() NOT NULL,
    yyyymm integer NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_fx_applied_rates_version_type CHECK (((version_type)::text = ANY ((ARRAY['forecast'::character varying, 'actual'::character varying])::text[]))),
    CONSTRAINT ck_fx_applied_rates_yyyymm_format CHECK (((((yyyymm / 100) >= 2000) AND ((yyyymm / 100) <= 2999)) AND (((yyyymm % 100) >= 1) AND ((yyyymm % 100) <= 12))))
);


--
-- Name: TABLE fx_applied_rates; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.fx_applied_rates IS '적용 환율(버전×대상월×통화) — 실적·속보 조합 계산 결과 스냅샷(파생 테이블)';


--
-- Name: COLUMN fx_applied_rates.version_type; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.fx_applied_rates.version_type IS 'forecast(속보) | actual(실적)';


--
-- Name: COLUMN fx_applied_rates.rule; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.fx_applied_rates.rule IS '과거 대상월의 실적 기준: avg(평균) | last(말일)';


--
-- Name: COLUMN fx_applied_rates.target_month; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.fx_applied_rates.target_month IS '적용 환율이 매겨지는 대상 월(1~12)';


--
-- Name: COLUMN fx_applied_rates.rate; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.fx_applied_rates.rate IS '원/통화 적용 환율. NULL은 ''그 달 원본 환율이 없어 적용할 환율이 없다''는 뜻이다 — 0(환율이 0원)과 구분한다';


--
-- Name: COLUMN fx_applied_rates.yyyymm; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.fx_applied_rates.yyyymm IS '버전의 기준 연월 YYYYMM 6자리 정수 (예: 202611)';


--
-- Name: COLUMN fx_applied_rates.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.fx_applied_rates.created_at IS '최초 입력 시각';


--
-- Name: COLUMN fx_applied_rates.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.fx_applied_rates.updated_at IS '마지막 갱신 시각';


--
-- Name: fx_applied_rates_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.fx_applied_rates_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: fx_applied_rates_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.fx_applied_rates_id_seq OWNED BY public.fx_applied_rates.id;


--
-- Name: guidelines; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.guidelines (
    id integer NOT NULL,
    account_key character varying(30) NOT NULL,
    applies_to character varying(20) NOT NULL,
    topic character varying(40) NOT NULL,
    text character varying(300) NOT NULL,
    source character varying(10) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_guidelines_applies_to CHECK (((applies_to)::text = ANY ((ARRAY['all'::character varying, 'chat'::character varying, 'variance_reason'::character varying, 'translate'::character varying])::text[]))),
    CONSTRAINT ck_guidelines_text_not_empty CHECK (((text)::text <> ''::text)),
    CONSTRAINT ck_guidelines_topic_not_empty CHECK (((topic)::text <> ''::text))
);


--
-- Name: TABLE guidelines; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.guidelines IS '담당자가 말로 등록한 업무 지침(AI-18). 주제(topic)를 키로 잡아 같은 주제를 다시 등록하면 덮어쓴다. account_key=''''는 전 계정 공통, applies_to로 적용 범위를 가른다.';


--
-- Name: COLUMN guidelines.account_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.guidelines.account_key IS '비용계정 키(accounts.key). 빈 문자열이면 전 계정 공통 지침 — 그 값을 FK로 표현할 수 없어 FK를 걸지 않고 엔드포인트가 확인한다';


--
-- Name: COLUMN guidelines.applies_to; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.guidelines.applies_to IS '적용 범위: all(어디서나) | chat(대화 답변) | variance_reason(증감사유 초안) | translate(회신 번역). 번역 지침이 대화 답변까지 바꾸면 엉뚱한 곳에 적용된다';


--
-- Name: COLUMN guidelines.topic; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.guidelines.topic IS '지침의 주제("금액 단위" · "사유 길이"). 같은 주제를 다시 등록하면 덮어쓰는 키다 — 같은 주제 지침이 둘 이상 살아 있으면 모델이 매번 다른 걸 고른다';


--
-- Name: COLUMN guidelines.text; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.guidelines.text IS '지침 문장 그대로("금액은 억원 단위로 쓴다"). 프롬프트에 이 문장이 그대로 들어간다';


--
-- Name: COLUMN guidelines.source; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.guidelines.source IS 'chat(챗봇으로 등록) | screen(화면에서 등록)';


--
-- Name: COLUMN guidelines.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.guidelines.created_at IS '처음 등록한 시각';


--
-- Name: COLUMN guidelines.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.guidelines.updated_at IS '같은 주제로 덮어쓴 시각';


--
-- Name: guidelines_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.guidelines_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: guidelines_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.guidelines_id_seq OWNED BY public.guidelines.id;


--
-- Name: management_plan_account_status; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.management_plan_account_status (
    id integer NOT NULL,
    year smallint NOT NULL,
    version_code character varying(4) NOT NULL,
    account_key character varying(32) NOT NULL,
    status character varying(10) NOT NULL,
    confirmed_at timestamp with time zone,
    note character varying(200) DEFAULT ''::character varying NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_management_plan_account_status_status CHECK (((status)::text = ANY ((ARRAY['drafting'::character varying, 'done'::character varying])::text[])))
);


--
-- Name: TABLE management_plan_account_status; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.management_plan_account_status IS '경영계획 버전×계정의 계정 확정 상태·확정 일시·확정 당시 단서(note). 행이 없으면 작성 중.';


--
-- Name: COLUMN management_plan_account_status.year; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.management_plan_account_status.year IS 'management_plan_versions.year';


--
-- Name: COLUMN management_plan_account_status.version_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.management_plan_account_status.version_code IS 'management_plan_versions.version_code';


--
-- Name: COLUMN management_plan_account_status.account_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.management_plan_account_status.account_key IS 'accounts.key (overseas, dep ...)';


--
-- Name: COLUMN management_plan_account_status.status; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.management_plan_account_status.status IS 'drafting(작성 중) | done(완료)';


--
-- Name: COLUMN management_plan_account_status.confirmed_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.management_plan_account_status.confirmed_at IS '완료로 바꾼 시각. 작성중으로 되돌리면 NULL로 지운다';


--
-- Name: COLUMN management_plan_account_status.note; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.management_plan_account_status.note IS '확정 당시 단서 (예: "미업로드 2개 포함 확정"). 작성중으로 되돌리면 비운다';


--
-- Name: COLUMN management_plan_account_status.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.management_plan_account_status.updated_at IS '마지막 갱신 시각';


--
-- Name: COLUMN management_plan_account_status.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.management_plan_account_status.created_at IS '최초 입력 시각';


--
-- Name: management_plan_account_status_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.management_plan_account_status_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: management_plan_account_status_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.management_plan_account_status_id_seq OWNED BY public.management_plan_account_status.id;


--
-- Name: management_plan_entries; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.management_plan_entries (
    id integer NOT NULL,
    year smallint NOT NULL,
    version_code character varying(4) NOT NULL,
    account_key character varying(32) NOT NULL,
    scope_code character varying(40) NOT NULL,
    category_code character varying(40) NOT NULL,
    label character varying(100),
    label_en character varying(100),
    anchor_key character varying(40),
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: TABLE management_plan_entries; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.management_plan_entries IS '계정×행×비용항목×경영계획버전 헤더. 실제 금액은 management_plan_entry_details 참조. 19개 계정이 공유.';


--
-- Name: COLUMN management_plan_entries.year; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.management_plan_entries.year IS 'management_plan_versions.year';


--
-- Name: COLUMN management_plan_entries.version_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.management_plan_entries.version_code IS 'management_plan_versions.version_code';


--
-- Name: COLUMN management_plan_entries.account_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.management_plan_entries.account_key IS 'accounts.key ("overseas", "dep", ...) — 가장 큰 분류';


--
-- Name: COLUMN management_plan_entries.scope_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.management_plan_entries.scope_code IS '계정 안의 행 그룹 식별자 (해외연구소는 연구소 pk, 없는 계정은 상수 "ALL")';


--
-- Name: COLUMN management_plan_entries.category_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.management_plan_entries.category_code IS 'scope 안의 세부 비용항목 키. 고정 enum 아닌 자유 문자열(커스텀 행은 임의 id)';


--
-- Name: COLUMN management_plan_entries.label; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.management_plan_entries.label IS '커스텀 category_code의 표시명(한글). 고정 항목은 NULL';


--
-- Name: COLUMN management_plan_entries.label_en; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.management_plan_entries.label_en IS '커스텀 category_code의 표시명(영문). 고정 항목은 NULL';


--
-- Name: COLUMN management_plan_entries.anchor_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.management_plan_entries.anchor_key IS '커스텀 행을 끼워 넣을 고정 category_code 바로 뒤. NULL이면 표 맨 끝';


--
-- Name: COLUMN management_plan_entries.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.management_plan_entries.updated_at IS '마지막 갱신 시각';


--
-- Name: COLUMN management_plan_entries.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.management_plan_entries.created_at IS '최초 입력 시각';


--
-- Name: management_plan_entries_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.management_plan_entries_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: management_plan_entries_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.management_plan_entries_id_seq OWNED BY public.management_plan_entries.id;


--
-- Name: management_plan_entry_details; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.management_plan_entry_details (
    id integer NOT NULL,
    plan_entry_id integer NOT NULL,
    year smallint DEFAULT '0'::smallint NOT NULL,
    period_type character varying(10) NOT NULL,
    period smallint DEFAULT '0'::smallint NOT NULL,
    col_name character varying(100) DEFAULT ''::character varying NOT NULL,
    amount numeric(14,2) DEFAULT '0'::numeric NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_management_plan_entry_details_period_type CHECK (((period_type)::text = ANY ((ARRAY['MONTH'::character varying, 'QUARTER'::character varying, 'YEAR'::character varying, 'CUSTOM'::character varying])::text[])))
);


--
-- Name: TABLE management_plan_entry_details; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.management_plan_entry_details IS 'management_plan_entries 헤더별 디테일 행(월·분기·연간·커스텀열).';


--
-- Name: COLUMN management_plan_entry_details.plan_entry_id; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.management_plan_entry_details.plan_entry_id IS 'management_plan_entries.id (헤더 삭제 시 디테일도 같이 삭제)';


--
-- Name: COLUMN management_plan_entry_details.year; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.management_plan_entry_details.year IS '이 금액이 속한 연도(헤더의 year와 동일)';


--
-- Name: COLUMN management_plan_entry_details.period_type; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.management_plan_entry_details.period_type IS 'MONTH | QUARTER | YEAR | CUSTOM';


--
-- Name: COLUMN management_plan_entry_details.period; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.management_plan_entry_details.period IS 'MONTH:1~12, QUARTER:1~4, YEAR:0, CUSTOM:0';


--
-- Name: COLUMN management_plan_entry_details.col_name; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.management_plan_entry_details.col_name IS 'CUSTOM일 때만 그 열의 라벨, 나머지는 ""';


--
-- Name: COLUMN management_plan_entry_details.amount; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.management_plan_entry_details.amount IS '금액';


--
-- Name: COLUMN management_plan_entry_details.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.management_plan_entry_details.updated_at IS '마지막 갱신 시각';


--
-- Name: COLUMN management_plan_entry_details.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.management_plan_entry_details.created_at IS '최초 입력 시각';


--
-- Name: management_plan_entry_details_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.management_plan_entry_details_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: management_plan_entry_details_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.management_plan_entry_details_id_seq OWNED BY public.management_plan_entry_details.id;


--
-- Name: management_plan_versions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.management_plan_versions (
    year smallint NOT NULL,
    version_code character varying(4) NOT NULL,
    is_confirmed boolean NOT NULL,
    is_final boolean NOT NULL,
    finalized_at date,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    reopened_at date,
    compare_version_code character varying(4)
);


--
-- Name: TABLE management_plan_versions; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.management_plan_versions IS '경영계획 버전(P00~P03 등) 목록 — 연도별로 여러 버전이 쌓이고 확정되면 보관된다';


--
-- Name: COLUMN management_plan_versions.year; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.management_plan_versions.year IS '경영계획 대상 연도';


--
-- Name: COLUMN management_plan_versions.version_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.management_plan_versions.version_code IS '연도 안에서의 차수 ("P00" | "P01" | ...)';


--
-- Name: COLUMN management_plan_versions.is_confirmed; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.management_plan_versions.is_confirmed IS '확정 여부 (false=작성 중)';


--
-- Name: COLUMN management_plan_versions.is_final; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.management_plan_versions.is_final IS '그 연도의 경영계획 대비 비교 기준이 되는 공식 버전인지';


--
-- Name: COLUMN management_plan_versions.finalized_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.management_plan_versions.finalized_at IS '확정일';


--
-- Name: COLUMN management_plan_versions.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.management_plan_versions.created_at IS '최초 생성 시각';


--
-- Name: COLUMN management_plan_versions.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.management_plan_versions.updated_at IS '마지막 갱신 시각';


--
-- Name: COLUMN management_plan_versions.reopened_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.management_plan_versions.reopened_at IS '확정됐다가 작성 중으로 돌아간 날 (마지막 한 번)';


--
-- Name: COLUMN management_plan_versions.compare_version_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.management_plan_versions.compare_version_code IS '이 차수를 볼 때 전실행으로 비교할 같은 해 이전 차수 (NULL이면 바로 앞 차수)';


--
-- Name: mst_asset_classes; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.mst_asset_classes (
    id integer NOT NULL,
    asset_class character varying(20) NOT NULL,
    class_text character varying(50) NOT NULL,
    code character varying(20) NOT NULL,
    name character varying(100) NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_mst_asset_classes_class_not_empty CHECK (((asset_class)::text <> ''::text))
);


--
-- Name: TABLE mst_asset_classes; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.mst_asset_classes IS '자산 Class → 비용계정(Cost Elem.) 매핑. 감가상각비만 쓴다. 신규 투자는 Asset Class가 없어 ''신규투자'' 한 줄을 약속된 키로 둔다.';


--
-- Name: COLUMN mst_asset_classes.asset_class; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_asset_classes.asset_class IS '자산 Class("16110100") 또는 Class가 없는 경우의 약속된 키("신규투자" · "전산기기(HPC)")';


--
-- Name: COLUMN mst_asset_classes.class_text; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_asset_classes.class_text IS '자산 Class명("기계장치")';


--
-- Name: COLUMN mst_asset_classes.code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_asset_classes.code IS '이 Class가 쓰는 Cost Elem.(비용계정 코드)';


--
-- Name: COLUMN mst_asset_classes.name; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_asset_classes.name IS '그 비용계정의 계정(5) = 계정명(확인용 사본)';


--
-- Name: COLUMN mst_asset_classes.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_asset_classes.updated_at IS '마지막으로 고친 시각';


--
-- Name: COLUMN mst_asset_classes.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_asset_classes.created_at IS '최초 입력 시각';


--
-- Name: mst_asset_classes_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.mst_asset_classes_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: mst_asset_classes_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.mst_asset_classes_id_seq OWNED BY public.mst_asset_classes.id;


--
-- Name: mst_change_logs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.mst_change_logs (
    id integer NOT NULL,
    table_key character varying(20) NOT NULL,
    scope character varying(24) NOT NULL,
    how character varying(8) NOT NULL,
    actor character varying(60) NOT NULL,
    note character varying(200) NOT NULL,
    rows_before integer NOT NULL,
    rows_after integer NOT NULL,
    added integer NOT NULL,
    removed integer NOT NULL,
    changed integer NOT NULL,
    detail_omitted boolean NOT NULL,
    summary text NOT NULL,
    changed_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_mst_change_logs_how CHECK (((how)::text = ANY ((ARRAY['screen'::character varying, 'upload'::character varying, 'copy'::character varying, 'seed'::character varying, 'chat'::character varying])::text[]))),
    CONSTRAINT ck_mst_change_logs_table_key CHECK (((table_key)::text = ANY ((ARRAY['cost_element'::character varying, 'asset_class'::character varying, 'dept'::character varying, 'plm'::character varying, 'product'::character varying, 'close_dept_rule'::character varying])::text[])))
);


--
-- Name: TABLE mst_change_logs; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.mst_change_logs IS '기준정보 변경 이력 헤더(저장 한 번 = 한 행). 바뀐 행 상세는 ref_change_rows. 변경이 없는 저장은 기록하지 않는다.';


--
-- Name: COLUMN mst_change_logs.table_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_change_logs.table_key IS '바뀐 표: cost_element | asset_class | dept | plm | product | close_dept_rule';


--
-- Name: COLUMN mst_change_logs.scope; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_change_logs.scope IS '적용 범위. 비용계정은 연도("2026"), 버전별 표는 버전 키("2026-09-forecast"), 자산 Class·전표 분류 기준은 범위가 없어 빈 문자열';


--
-- Name: COLUMN mst_change_logs.how; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_change_logs.how IS 'screen(화면에서 표 저장) | upload(엑셀·텍스트 업로드) | copy(전월·전년 복사) | seed | chat';


--
-- Name: COLUMN mst_change_logs.actor; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_change_logs.actor IS '고친 사람(화면이 보낸 이름). 로그인이 없어 빈 문자열일 수 있다';


--
-- Name: COLUMN mst_change_logs.note; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_change_logs.note IS '업로드면 파일명, 복사면 복사 출처 버전·연도 등 그 저장의 단서';


--
-- Name: COLUMN mst_change_logs.rows_before; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_change_logs.rows_before IS '저장 전 표의 행 수';


--
-- Name: COLUMN mst_change_logs.rows_after; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_change_logs.rows_after IS '저장 후 표의 행 수';


--
-- Name: COLUMN mst_change_logs.added; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_change_logs.added IS '추가된 행 수';


--
-- Name: COLUMN mst_change_logs.removed; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_change_logs.removed IS '없어진 행 수';


--
-- Name: COLUMN mst_change_logs.changed; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_change_logs.changed IS '값이 바뀐 행 수';


--
-- Name: COLUMN mst_change_logs.detail_omitted; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_change_logs.detail_omitted IS 'True면 바뀐 행이 상한(200행)을 넘어 상세를 남기지 않았다는 뜻. 상세가 없는 것과 안 바뀐 것을 화면이 구분해야 해서 플래그로 남긴다';


--
-- Name: COLUMN mst_change_logs.summary; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_change_logs.summary IS '한 줄 요약("부서코드 18행 → 3행 · 삭제 15"). 목록 화면이 그대로 쓴다';


--
-- Name: COLUMN mst_change_logs.changed_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_change_logs.changed_at IS '저장한 시각';


--
-- Name: COLUMN mst_change_logs.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_change_logs.created_at IS '최초 입력 시각';


--
-- Name: COLUMN mst_change_logs.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_change_logs.updated_at IS '마지막 갱신 시각';


--
-- Name: mst_change_logs_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.mst_change_logs_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: mst_change_logs_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.mst_change_logs_id_seq OWNED BY public.mst_change_logs.id;


--
-- Name: mst_change_rows; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.mst_change_rows (
    id integer NOT NULL,
    log_id integer NOT NULL,
    row_key character varying(80) NOT NULL,
    change character varying(3) NOT NULL,
    before jsonb NOT NULL,
    after jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_mst_change_rows_change CHECK (((change)::text = ANY ((ARRAY['add'::character varying, 'del'::character varying, 'chg'::character varying])::text[])))
);


--
-- Name: TABLE mst_change_rows; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.mst_change_rows IS '기준정보 변경에서 바뀐 행의 before/after(바뀐 칸만). 상한을 넘으면 행이 없다.';


--
-- Name: COLUMN mst_change_rows.log_id; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_change_rows.log_id IS 'ref_change_logs.id';


--
-- Name: COLUMN mst_change_rows.row_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_change_rows.row_key IS '그 표에서 행을 가리키는 키(부서코드 · 과제코드 · device · "Cost Elem.|구분#n")';


--
-- Name: COLUMN mst_change_rows.change; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_change_rows.change IS 'add(추가) | del(삭제) | chg(값 변경)';


--
-- Name: COLUMN mst_change_rows.before; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_change_rows.before IS '바뀐 칸의 이전 값(추가된 행은 빈 객체)';


--
-- Name: COLUMN mst_change_rows.after; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_change_rows.after IS '바뀐 칸의 새 값(없어진 행은 빈 객체)';


--
-- Name: COLUMN mst_change_rows.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_change_rows.created_at IS '최초 입력 시각';


--
-- Name: COLUMN mst_change_rows.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_change_rows.updated_at IS '마지막 갱신 시각';


--
-- Name: mst_change_rows_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.mst_change_rows_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: mst_change_rows_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.mst_change_rows_id_seq OWNED BY public.mst_change_rows.id;


--
-- Name: mst_cost_element_snapshots; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.mst_cost_element_snapshots (
    id integer NOT NULL,
    basis_year smallint NOT NULL,
    version_type character varying(10) NOT NULL,
    version_seq smallint NOT NULL,
    source_year smallint NOT NULL,
    sort_order smallint NOT NULL,
    gb character varying(20) NOT NULL,
    code character varying(20) NOT NULL,
    a1 character varying(40) NOT NULL,
    a2 character varying(40) NOT NULL,
    a3 character varying(40) NOT NULL,
    a4 character varying(40) NOT NULL,
    name character varying(100) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    account_key character varying(32) DEFAULT ''::character varying NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_mst_cost_element_snapshots_seq CHECK (((version_seq >= 0) AND (version_seq <= 99))),
    CONSTRAINT ck_mst_cost_element_snapshots_version_type CHECK (((version_type)::text = ANY ((ARRAY['forecast'::character varying, 'actual'::character varying, 'plan'::character varying])::text[])))
);


--
-- Name: TABLE mst_cost_element_snapshots; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.mst_cost_element_snapshots IS '버전(연·종류·월/P번호)을 처음 열 때 복사한 비용계정 사본. 연도표를 나중에 고쳐도 지난 버전 계정명이 소급해 바뀌지 않게 한다.';


--
-- Name: COLUMN mst_cost_element_snapshots.basis_year; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_cost_element_snapshots.basis_year IS '버전의 대상 연도';


--
-- Name: COLUMN mst_cost_element_snapshots.version_type; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_cost_element_snapshots.version_type IS 'forecast(속보) | actual(실적) | plan(경영계획)';


--
-- Name: COLUMN mst_cost_element_snapshots.version_seq; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_cost_element_snapshots.version_seq IS '속보·실적이면 월(1~12), 경영계획이면 P 번호(P01 → 1)';


--
-- Name: COLUMN mst_cost_element_snapshots.source_year; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_cost_element_snapshots.source_year IS '이 사본을 떠 온 연도표의 연도(그 연도 표가 없으면 그 이하 가장 최근 연도)';


--
-- Name: COLUMN mst_cost_element_snapshots.sort_order; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_cost_element_snapshots.sort_order IS '사본 안의 행 순서(원본 연도표 순서 그대로)';


--
-- Name: COLUMN mst_cost_element_snapshots.gb; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_cost_element_snapshots.gb IS '복사 시점의 구분';


--
-- Name: COLUMN mst_cost_element_snapshots.code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_cost_element_snapshots.code IS '복사 시점의 Cost Elem.';


--
-- Name: COLUMN mst_cost_element_snapshots.a1; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_cost_element_snapshots.a1 IS '복사 시점의 계정(1)';


--
-- Name: COLUMN mst_cost_element_snapshots.a2; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_cost_element_snapshots.a2 IS '복사 시점의 계정(2)';


--
-- Name: COLUMN mst_cost_element_snapshots.a3; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_cost_element_snapshots.a3 IS '복사 시점의 계정(3)';


--
-- Name: COLUMN mst_cost_element_snapshots.a4; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_cost_element_snapshots.a4 IS '복사 시점의 계정(4)';


--
-- Name: COLUMN mst_cost_element_snapshots.name; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_cost_element_snapshots.name IS '복사 시점의 계정(5) = 계정명';


--
-- Name: COLUMN mst_cost_element_snapshots.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_cost_element_snapshots.created_at IS '사본을 만든 시각(=그 버전을 처음 연 시각)';


--
-- Name: COLUMN mst_cost_element_snapshots.account_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_cost_element_snapshots.account_key IS '이 ERP 코드가 들어가는 편성 계정(accounts.key). 빈 문자열이면 미지정 — 오류가 아니라 ''기준정보에 아직 안 채운 코드''다. FK를 걸지 않는 이유가 그 빈 문자열이다';


--
-- Name: COLUMN mst_cost_element_snapshots.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_cost_element_snapshots.updated_at IS '마지막 갱신 시각';


--
-- Name: mst_cost_element_snapshots_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.mst_cost_element_snapshots_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: mst_cost_element_snapshots_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.mst_cost_element_snapshots_id_seq OWNED BY public.mst_cost_element_snapshots.id;


--
-- Name: mst_cost_elements; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.mst_cost_elements (
    id integer NOT NULL,
    year smallint NOT NULL,
    sort_order smallint NOT NULL,
    gb character varying(20) NOT NULL,
    code character varying(20) NOT NULL,
    a1 character varying(40) NOT NULL,
    a2 character varying(40) NOT NULL,
    a3 character varying(40) NOT NULL,
    a4 character varying(40) NOT NULL,
    name character varying(100) NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    account_key character varying(32) DEFAULT ''::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_mst_cost_elements_code_not_empty CHECK (((code)::text <> ''::text))
);


--
-- Name: TABLE mst_cost_elements; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.mst_cost_elements IS '기준정보 › 비용계정(Cost Elem.) 연 단위 마스터. 표 순서가 키라 연도 전체를 교체해서 쓴다 — 같은 Cost Elem.이 구분만 달리 두 줄 있을 수 있다.';


--
-- Name: COLUMN mst_cost_elements.year; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_cost_elements.year IS '이 계정 체계를 쓰는 회계연도';


--
-- Name: COLUMN mst_cost_elements.sort_order; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_cost_elements.sort_order IS '그 연도 표 안의 행 순서(0부터). code가 아니라 이 값이 키다';


--
-- Name: COLUMN mst_cost_elements.gb; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_cost_elements.gb IS '구분("감가상각비" · "위탁용역비" · "생소비" …). 어느 계정 화면이 쓰는 계정인지 알려주는 꼬리표';


--
-- Name: COLUMN mst_cost_elements.code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_cost_elements.code IS 'Cost Elem.(ERP 비용계정 코드, "53450300"). 모든 계정 화면이 이 값으로 계정명을 찾는다';


--
-- Name: COLUMN mst_cost_elements.a1; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_cost_elements.a1 IS '계정(1) — 최상위 분류("03 경비")';


--
-- Name: COLUMN mst_cost_elements.a2; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_cost_elements.a2 IS '계정(2)("05 자산성경비")';


--
-- Name: COLUMN mst_cost_elements.a3; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_cost_elements.a3 IS '계정(3)("21 감가상각비")';


--
-- Name: COLUMN mst_cost_elements.a4; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_cost_elements.a4 IS '계정(4)("36 감가상각비")';


--
-- Name: COLUMN mst_cost_elements.name; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_cost_elements.name IS '계정(5) = 계정명("감가상각비-기계장치"). 표·엑셀에 찍히는 이름';


--
-- Name: COLUMN mst_cost_elements.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_cost_elements.updated_at IS '마지막으로 고친 시각';


--
-- Name: COLUMN mst_cost_elements.account_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_cost_elements.account_key IS '이 ERP 코드가 들어가는 편성 계정(accounts.key). 빈 문자열이면 미지정 — 오류가 아니라 ''기준정보에 아직 안 채운 코드''다. FK를 걸지 않는 이유가 그 빈 문자열이다';


--
-- Name: COLUMN mst_cost_elements.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_cost_elements.created_at IS '최초 입력 시각';


--
-- Name: mst_cost_elements_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.mst_cost_elements_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: mst_cost_elements_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.mst_cost_elements_id_seq OWNED BY public.mst_cost_elements.id;


--
-- Name: mst_dept_codes; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.mst_dept_codes (
    id integer NOT NULL,
    basis_year smallint NOT NULL,
    version_type character varying(10) NOT NULL,
    version_seq smallint NOT NULL,
    code character varying(20) NOT NULL,
    job_category character varying(20) NOT NULL,
    name character varying(60) NOT NULL,
    budget_unit character varying(20) NOT NULL,
    team_s character varying(60) NOT NULL,
    team_m character varying(60) NOT NULL,
    team_l character varying(60) NOT NULL,
    functional_area character varying(10) NOT NULL,
    fam3 character varying(30) NOT NULL,
    is_rep boolean NOT NULL,
    state character varying(4) NOT NULL,
    updated_on character varying(10) NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    is_shared boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_mst_dept_codes_seq CHECK (((version_seq >= 0) AND (version_seq <= 99))),
    CONSTRAINT ck_mst_dept_codes_state CHECK (((state)::text = ANY ((ARRAY['사용'::character varying, '폐기'::character varying])::text[]))),
    CONSTRAINT ck_mst_dept_codes_version_type CHECK (((version_type)::text = ANY ((ARRAY['forecast'::character varying, 'actual'::character varying, 'plan'::character varying])::text[])))
);


--
-- Name: TABLE mst_dept_codes; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.mst_dept_codes IS '기준정보 › 부서코드(Cost Center) — 버전별. 조직 개편이 지난 버전 검증 결과를 바꾸지 않도록 버전마다 따로 둔다. 새 버전은 직전 버전을 복사해 시작한다.';


--
-- Name: COLUMN mst_dept_codes.basis_year; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_dept_codes.basis_year IS '버전의 대상 연도';


--
-- Name: COLUMN mst_dept_codes.version_type; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_dept_codes.version_type IS 'forecast(속보) | actual(실적) | plan(경영계획)';


--
-- Name: COLUMN mst_dept_codes.version_seq; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_dept_codes.version_seq IS '속보·실적이면 월(1~12), 경영계획이면 P 번호';


--
-- Name: COLUMN mst_dept_codes.code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_dept_codes.code IS 'Cost Center("C10I3000"). 업로드 편성값의 귀속부서와 맞대는 키';


--
-- Name: COLUMN mst_dept_codes.job_category; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_dept_codes.job_category IS 'Job Category("AAA")';


--
-- Name: COLUMN mst_dept_codes.name; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_dept_codes.name IS 'Name = 부서명("SoC설계그룹")';


--
-- Name: COLUMN mst_dept_codes.budget_unit; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_dept_codes.budget_unit IS 'Budget Unit("C100GEAA")';


--
-- Name: COLUMN mst_dept_codes.team_s; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_dept_codes.team_s IS '팀실 小("SOC개발실"). 신규 투자의 조직 이름과 맞대는 키';


--
-- Name: COLUMN mst_dept_codes.team_m; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_dept_codes.team_m IS '팀실 中';


--
-- Name: COLUMN mst_dept_codes.team_l; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_dept_codes.team_l IS '팀실 大("System LSI사업부")';


--
-- Name: COLUMN mst_dept_codes.functional_area; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_dept_codes.functional_area IS 'Functional Area("6000"). 집계·분석의 FA 묶음 키';


--
-- Name: COLUMN mst_dept_codes.fam3; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_dept_codes.fam3 IS '제품군 FAM3 코드(화면 표에는 없지만 생소비·정률기술료가 쓴다)';


--
-- Name: COLUMN mst_dept_codes.is_rep; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_dept_codes.is_rep IS '대표코드 여부. 팀실 小 하나당 하나여야 한다(둘 이상이면 화면이 경고 — DB는 막지 않는다)';


--
-- Name: COLUMN mst_dept_codes.state; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_dept_codes.state IS '사용 | 폐기. 폐기 코드로 올라온 편성값은 [검증]에서 대체 부서를 지정한다';


--
-- Name: COLUMN mst_dept_codes.updated_on; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_dept_codes.updated_on IS '업데이트 일자("2026.01.26") — 인사·조직에서 받은 표의 기준일 그대로';


--
-- Name: COLUMN mst_dept_codes.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_dept_codes.updated_at IS '마지막으로 고친 시각';


--
-- Name: COLUMN mst_dept_codes.is_shared; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_dept_codes.is_shared IS '공용 부서코드 여부(NRE 공용 등). True면 전표만 보고 연구소를 가를 수 없어 실적결산 2단계가 적요의 CP 표시까지 본다 — 있으면 CP(미청구 NRE), 없으면 해외연구소 실적 제외';


--
-- Name: COLUMN mst_dept_codes.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_dept_codes.created_at IS '최초 입력 시각';


--
-- Name: mst_dept_codes_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.mst_dept_codes_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: mst_dept_codes_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.mst_dept_codes_id_seq OWNED BY public.mst_dept_codes.id;


--
-- Name: mst_fx_rates; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.mst_fx_rates (
    id integer NOT NULL,
    yyyymm integer NOT NULL,
    currency_code character varying(3) NOT NULL,
    kind character varying(10) NOT NULL,
    rate numeric(14,6) DEFAULT '0'::numeric NOT NULL,
    source_file character varying(255),
    uploaded_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_mst_fx_rates_kind CHECK (((kind)::text = ANY ((ARRAY['actual_avg'::character varying, 'actual_eom'::character varying, 'forecast'::character varying, 'plan'::character varying])::text[]))),
    CONSTRAINT ck_mst_fx_rates_yyyymm_format CHECK (((((yyyymm / 100) >= 2000) AND ((yyyymm / 100) <= 2999)) AND (((yyyymm % 100) >= 1) AND ((yyyymm % 100) <= 12))))
);


--
-- Name: TABLE mst_fx_rates; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.mst_fx_rates IS '실적(월평균·말일)·속보·경영 환율 원본 입력(연월×통화×종류, 값 1개+업로드 정보).';


--
-- Name: COLUMN mst_fx_rates.yyyymm; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_fx_rates.yyyymm IS '연월 YYYYMM 6자리 정수 (예: 202609)';


--
-- Name: COLUMN mst_fx_rates.kind; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_fx_rates.kind IS 'actual_avg | actual_eom | forecast | plan';


--
-- Name: COLUMN mst_fx_rates.rate; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_fx_rates.rate IS '환율 값';


--
-- Name: COLUMN mst_fx_rates.source_file; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_fx_rates.source_file IS '업로드한 원본 파일명';


--
-- Name: COLUMN mst_fx_rates.uploaded_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_fx_rates.uploaded_at IS '업로드 시각';


--
-- Name: COLUMN mst_fx_rates.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_fx_rates.created_at IS '최초 입력 시각';


--
-- Name: COLUMN mst_fx_rates.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_fx_rates.updated_at IS '마지막 갱신 시각';


--
-- Name: mst_fx_rates_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.mst_fx_rates_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: mst_fx_rates_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.mst_fx_rates_id_seq OWNED BY public.mst_fx_rates.id;


--
-- Name: mst_plm_tasks; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.mst_plm_tasks (
    id integer NOT NULL,
    basis_year smallint NOT NULL,
    version_type character varying(10) NOT NULL,
    version_seq smallint NOT NULL,
    task_code character varying(40) NOT NULL,
    product character varying(60) NOT NULL,
    name character varying(80) NOT NULL,
    nickname character varying(40) NOT NULL,
    status character varying(10) NOT NULL,
    plan_start character varying(10) NOT NULL,
    plan_end character varying(10) NOT NULL,
    stage character varying(10) NOT NULL,
    target_type character varying(20) NOT NULL,
    target_subtype character varying(30) NOT NULL,
    stage_start character varying(10) NOT NULL,
    stage_end character varying(10) NOT NULL,
    project_manager character varying(60) NOT NULL,
    project_leader character varying(60) NOT NULL,
    owner character varying(60) NOT NULL,
    created_on character varying(10) NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_mst_plm_tasks_code_not_empty CHECK (((task_code)::text <> ''::text)),
    CONSTRAINT ck_mst_plm_tasks_seq CHECK (((version_seq >= 0) AND (version_seq <= 99))),
    CONSTRAINT ck_mst_plm_tasks_version_type CHECK (((version_type)::text = ANY ((ARRAY['forecast'::character varying, 'actual'::character varying, 'plan'::character varying])::text[])))
);


--
-- Name: TABLE mst_plm_tasks; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.mst_plm_tasks IS '기준정보 › PLM 과제 — 버전별. status=''Drop''인 과제가 위탁용역비 [검증]의 Drop 과제 판정에 쓰인다(과제 코드 기준).';


--
-- Name: COLUMN mst_plm_tasks.basis_year; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_plm_tasks.basis_year IS '버전의 대상 연도';


--
-- Name: COLUMN mst_plm_tasks.version_type; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_plm_tasks.version_type IS 'forecast(속보) | actual(실적) | plan(경영계획)';


--
-- Name: COLUMN mst_plm_tasks.version_seq; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_plm_tasks.version_seq IS '속보·실적이면 월(1~12), 경영계획이면 P 번호';


--
-- Name: COLUMN mst_plm_tasks.task_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_plm_tasks.task_code IS '과제 코드("S5E9965-A01"). 계약의 PLM Code와 맞대는 키';


--
-- Name: COLUMN mst_plm_tasks.product; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_plm_tasks.product IS '제품("APPLICATION PROCESSOR")';


--
-- Name: COLUMN mst_plm_tasks.name; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_plm_tasks.name IS '과제명';


--
-- Name: COLUMN mst_plm_tasks.nickname; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_plm_tasks.nickname IS 'Nickname("Vanguard")';


--
-- Name: COLUMN mst_plm_tasks.status; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_plm_tasks.status IS '상태(Drop | Hold | 정상완료 | 정상진행 | 지연완료 | 지연진행). ''Drop''만 검증에 쓰인다';


--
-- Name: COLUMN mst_plm_tasks.plan_start; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_plm_tasks.plan_start IS '과제 시작 계획일';


--
-- Name: COLUMN mst_plm_tasks.plan_end; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_plm_tasks.plan_end IS '과제 완료 계획일';


--
-- Name: COLUMN mst_plm_tasks.stage; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_plm_tasks.stage IS '현재 Stage("PI" · "ES" · "CS")';


--
-- Name: COLUMN mst_plm_tasks.target_type; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_plm_tasks.target_type IS '대상 유형("SOC" · "SENSOR" · "LSI")';


--
-- Name: COLUMN mst_plm_tasks.target_subtype; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_plm_tasks.target_subtype IS '대상 상세 유형("Mobile AP")';


--
-- Name: COLUMN mst_plm_tasks.stage_start; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_plm_tasks.stage_start IS '현재 Stage 시작 계획일';


--
-- Name: COLUMN mst_plm_tasks.stage_end; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_plm_tasks.stage_end IS '현재 Stage 완료 계획일';


--
-- Name: COLUMN mst_plm_tasks.project_manager; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_plm_tasks.project_manager IS 'Project Manager';


--
-- Name: COLUMN mst_plm_tasks.project_leader; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_plm_tasks.project_leader IS 'Project Leader';


--
-- Name: COLUMN mst_plm_tasks.owner; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_plm_tasks.owner IS '소유자';


--
-- Name: COLUMN mst_plm_tasks.created_on; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_plm_tasks.created_on IS 'PLM에서의 과제 생성일';


--
-- Name: COLUMN mst_plm_tasks.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_plm_tasks.updated_at IS '마지막으로 고친 시각';


--
-- Name: COLUMN mst_plm_tasks.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_plm_tasks.created_at IS '최초 입력 시각';


--
-- Name: mst_plm_tasks_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.mst_plm_tasks_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: mst_plm_tasks_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.mst_plm_tasks_id_seq OWNED BY public.mst_plm_tasks.id;


--
-- Name: mst_products; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.mst_products (
    id integer NOT NULL,
    basis_year smallint NOT NULL,
    version_type character varying(10) NOT NULL,
    version_seq smallint NOT NULL,
    device character varying(60) NOT NULL,
    yyyy character varying(4) NOT NULL,
    sel_code character varying(20) NOT NULL,
    section character varying(20) NOT NULL,
    sale_device character varying(60) NOT NULL,
    gr_device character varying(60) NOT NULL,
    fam1_code character varying(30) NOT NULL,
    fam2_code character varying(30) NOT NULL,
    fam3_code character varying(30) NOT NULL,
    fam4_code character varying(30) NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_mst_products_device_not_empty CHECK (((device)::text <> ''::text)),
    CONSTRAINT ck_mst_products_seq CHECK (((version_seq >= 0) AND (version_seq <= 99))),
    CONSTRAINT ck_mst_products_version_type CHECK (((version_type)::text = ANY ((ARRAY['forecast'::character varying, 'actual'::character varying, 'plan'::character varying])::text[])))
);


--
-- Name: TABLE mst_products; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.mst_products IS '기준정보 › 제품정보(SC_FMMS). 제품 → 제품군(fam1~fam4) 매핑을 여러 계정이 같이 쓴다. 버전별이고 새 버전은 직전 버전을 복사해 시작한다.';


--
-- Name: COLUMN mst_products.basis_year; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_products.basis_year IS '버전의 대상 연도';


--
-- Name: COLUMN mst_products.version_type; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_products.version_type IS 'forecast(속보) | actual(실적) | plan(경영계획)';


--
-- Name: COLUMN mst_products.version_seq; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_products.version_seq IS '속보·실적이면 월(1~12), 경영계획이면 P 번호';


--
-- Name: COLUMN mst_products.device; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_products.device IS '제품 코드(SC_FMMS의 device, "SA59955"). 이 표의 키';


--
-- Name: COLUMN mst_products.yyyy; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_products.yyyy IS 'SC_FMMS 파일의 연도 칼럼';


--
-- Name: COLUMN mst_products.sel_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_products.sel_code IS 'SC_FMMS 추출 코드("M2609A")';


--
-- Name: COLUMN mst_products.section; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_products.section IS '구분("FABLSS")';


--
-- Name: COLUMN mst_products.sale_device; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_products.sale_device IS '판매 제품 코드';


--
-- Name: COLUMN mst_products.gr_device; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_products.gr_device IS '그룹 제품 코드';


--
-- Name: COLUMN mst_products.fam1_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_products.fam1_code IS '제품군 FAM1';


--
-- Name: COLUMN mst_products.fam2_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_products.fam2_code IS '제품군 FAM2';


--
-- Name: COLUMN mst_products.fam3_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_products.fam3_code IS '제품군 FAM3 — 정률기술료의 NRE 판정·배부 검증이 쓰는 값';


--
-- Name: COLUMN mst_products.fam4_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_products.fam4_code IS '제품군 FAM4';


--
-- Name: COLUMN mst_products.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_products.updated_at IS '마지막으로 고친 시각';


--
-- Name: COLUMN mst_products.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.mst_products.created_at IS '최초 입력 시각';


--
-- Name: mst_products_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.mst_products_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: mst_products_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.mst_products_id_seq OWNED BY public.mst_products.id;


--
-- Name: overseas_actual_first_rows; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.overseas_actual_first_rows (
    id integer NOT NULL,
    lab_code character varying(10) NOT NULL,
    local_amount numeric(18,2) DEFAULT '0'::numeric NOT NULL,
    usd_amount numeric(18,2),
    reason_text text DEFAULT ''::text NOT NULL,
    source_file character varying(255) DEFAULT ''::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    yyyymm integer NOT NULL,
    CONSTRAINT ck_overseas_actual_first_rows_yyyymm_format CHECK (((((yyyymm / 100) >= 2000) AND ((yyyymm / 100) <= 2999)) AND (((yyyymm % 100) >= 1) AND ((yyyymm % 100) <= 12))))
);


--
-- Name: TABLE overseas_actual_first_rows; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.overseas_actual_first_rows IS '실적 1차 분석(ERP 약식)의 연구소별 그 달 총액 + 1차 사유. 2차(PL, cost_entries)와 별도로 저장해 이미 보고한 1차 값이 2차 업로드에 덮이지 않게 한다.';


--
-- Name: COLUMN overseas_actual_first_rows.lab_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_actual_first_rows.lab_code IS '연구소 코드(overseas_labs.lab_code, 파트 없이 — 1차는 연구소 총액만 올라온다)';


--
-- Name: COLUMN overseas_actual_first_rows.local_amount; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_actual_first_rows.local_amount IS '그 달 연구소 총액(현지통화). 통화는 그 시점 연구소 기준정보의 currency';


--
-- Name: COLUMN overseas_actual_first_rows.usd_amount; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_actual_first_rows.usd_amount IS 'ERP가 $ 환산액을 같이 준 경우의 값(K$). NULL이면 환율로 계산한다';


--
-- Name: COLUMN overseas_actual_first_rows.reason_text; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_actual_first_rows.reason_text IS '1차 사유. 2차 사유(overseas_variance_reasons)와 별도로 보관한다';


--
-- Name: COLUMN overseas_actual_first_rows.source_file; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_actual_first_rows.source_file IS '업로드한 ERP 약식 파일명';


--
-- Name: COLUMN overseas_actual_first_rows.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_actual_first_rows.created_at IS '처음 저장한 시각';


--
-- Name: COLUMN overseas_actual_first_rows.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_actual_first_rows.updated_at IS '마지막 갱신 시각';


--
-- Name: COLUMN overseas_actual_first_rows.yyyymm; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_actual_first_rows.yyyymm IS '실적 대상 연월 YYYYMM 6자리 정수 (예: 202609)';


--
-- Name: overseas_actual_first_rows_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.overseas_actual_first_rows_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: overseas_actual_first_rows_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.overseas_actual_first_rows_id_seq OWNED BY public.overseas_actual_first_rows.id;


--
-- Name: overseas_cost_headers; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.overseas_cost_headers (
    id integer NOT NULL,
    lab_pk character varying(20) NOT NULL,
    version_type character varying(10) NOT NULL,
    yyyymm integer NOT NULL,
    col_key character varying(10) NOT NULL,
    label character varying(100) NOT NULL,
    source_file character varying(255) DEFAULT ''::character varying NOT NULL,
    uploaded_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_overseas_cost_headers_col_key CHECK (((col_key)::text ~ '^(m[1-9][0-9]?|q[1-4]|y)$'::text)),
    CONSTRAINT ck_overseas_cost_headers_version_type CHECK (((version_type)::text = ANY ((ARRAY['forecast'::character varying, 'actual'::character varying])::text[]))),
    CONSTRAINT ck_overseas_cost_headers_yyyymm_format CHECK (((((yyyymm / 100) >= 2000) AND ((yyyymm / 100) <= 2999)) AND (((yyyymm % 100) >= 1) AND ((yyyymm % 100) <= 12))))
);


--
-- Name: TABLE overseas_cost_headers; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.overseas_cost_headers IS '연구소 비용 시트의 기간 열 머리글 원문(연구소×버전×기준월×열). 취합 비용 표가 코드가 만든 ''1월'' 대신 이 글자를 그대로 보여준다. 집계·증감분석 표는 쓰지 않는다.';


--
-- Name: COLUMN overseas_cost_headers.lab_pk; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cost_headers.lab_pk IS '연구소 식별 키(overseas_labs.pk — 파트까지, 예 "SARC:CPU")';


--
-- Name: COLUMN overseas_cost_headers.version_type; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cost_headers.version_type IS 'forecast(속보) | actual(실적)';


--
-- Name: COLUMN overseas_cost_headers.yyyymm; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cost_headers.yyyymm IS '이 파일이 속한 편성 기준연월 "YYYYMM"(cost_entries.yyyymm과 같은 기준)';


--
-- Name: COLUMN overseas_cost_headers.col_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cost_headers.col_key IS '열 자리. "m1".."m12"는 월(기간을 12개월 너머로 받으면 "m13"…), "q1".."q4"는 분기, "y"는 연간';


--
-- Name: COLUMN overseas_cost_headers.label; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cost_headers.label IS '파일 머리글 글자 그대로(예 "''26.1월 실적")';


--
-- Name: COLUMN overseas_cost_headers.source_file; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cost_headers.source_file IS '이 머리글을 읽어 온 원본 파일명';


--
-- Name: COLUMN overseas_cost_headers.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cost_headers.created_at IS '최초 입력 시각';


--
-- Name: COLUMN overseas_cost_headers.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cost_headers.updated_at IS '마지막 갱신 시각';


--
-- Name: overseas_cost_headers_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.overseas_cost_headers_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: overseas_cost_headers_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.overseas_cost_headers_id_seq OWNED BY public.overseas_cost_headers.id;


--
-- Name: overseas_cp_rates; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.overseas_cp_rates (
    id integer NOT NULL,
    year character varying(4) NOT NULL,
    row_no smallint NOT NULL,
    cl character varying(40) NOT NULL,
    labor_cost numeric(14,2) NOT NULL,
    pm numeric(10,2) NOT NULL,
    labor numeric(14,2) NOT NULL,
    uploaded_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    yyyymm integer NOT NULL,
    CONSTRAINT ck_overseas_cp_rates_yyyymm CHECK (((yyyymm = 0) OR ((((yyyymm / 100) >= 2000) AND ((yyyymm / 100) <= 2999)) AND (((yyyymm % 100) >= 1) AND ((yyyymm % 100) <= 12)))))
);


--
-- Name: TABLE overseas_cp_rates; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.overseas_cp_rates IS 'CP 계약 ① 인건비 단가표(직급별 Labor Cost · P/M). overseas_cp_rows와 같은 연도 × 적용 시점 스냅샷';


--
-- Name: COLUMN overseas_cp_rates.year; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cp_rates.year IS 'CP 계약 연도';


--
-- Name: COLUMN overseas_cp_rates.row_no; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cp_rates.row_no IS '계약서 표 안의 행 순서(1부터)';


--
-- Name: COLUMN overseas_cp_rates.cl; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cp_rates.cl IS '직급(CLs) — ③의 Job Title과 맞춰 Labor Cost를 찾는다';


--
-- Name: COLUMN overseas_cp_rates.labor_cost; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cp_rates.labor_cost IS 'Labor Cost($, 1 P/M 단가)';


--
-- Name: COLUMN overseas_cp_rates.pm; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cp_rates.pm IS 'P/M';


--
-- Name: COLUMN overseas_cp_rates.labor; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cp_rates.labor IS '인건비($) = Labor Cost × P/M';


--
-- Name: COLUMN overseas_cp_rates.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cp_rates.created_at IS '최초 입력 시각';


--
-- Name: COLUMN overseas_cp_rates.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cp_rates.updated_at IS '마지막 갱신 시각';


--
-- Name: COLUMN overseas_cp_rates.yyyymm; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cp_rates.yyyymm IS '이 값이 적용되기 시작하는 편성 기준연월 YYYYMM 정수. 0 = 처음부터(이력이 생기기 전부터 쓰던 값)';


--
-- Name: overseas_cp_rates_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.overseas_cp_rates_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: overseas_cp_rates_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.overseas_cp_rates_id_seq OWNED BY public.overseas_cp_rates.id;


--
-- Name: overseas_cp_rows; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.overseas_cp_rows (
    id integer NOT NULL,
    year character varying(4) NOT NULL,
    poc_type character varying(40) NOT NULL,
    poc_proj character varying(100) NOT NULL,
    poc_desc character varying(500) NOT NULL,
    title character varying(100) NOT NULL,
    dedicated numeric(10,2) NOT NULL,
    common numeric(10,2) NOT NULL,
    man_month numeric(10,2) NOT NULL,
    cost_year numeric(14,2) NOT NULL,
    poc_cost_sum numeric(14,2) NOT NULL,
    poc_mm_sum numeric(10,2) NOT NULL,
    poc_direct numeric(14,2) NOT NULL,
    poc_ovh numeric(14,2) NOT NULL,
    poc_total numeric(14,2) NOT NULL,
    source_file character varying(255) NOT NULL,
    uploaded_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    overhead_pct numeric(6,2),
    yyyymm integer NOT NULL,
    CONSTRAINT ck_overseas_cp_rows_yyyymm CHECK (((yyyymm = 0) OR ((((yyyymm / 100) >= 2000) AND ((yyyymm / 100) <= 2999)) AND (((yyyymm % 100) >= 1) AND ((yyyymm % 100) <= 12)))))
);


--
-- Name: TABLE overseas_cp_rows; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.overseas_cp_rows IS 'CP 계약 업로드(연간) 시점별 스냅샷. POC(프로젝트)×직급 하나당 1행, POC 헤더값은 각 행에 반복 저장. 어떤 버전을 볼 때 effective_from이 그 버전 시점 이하인 가장 최근 세트를 통째로 쓴다 — 계약액을 고쳐도 지난 버전의 분기 정산액이 소급해서 바뀌지 않게 한다. version은 그 세트의 차수(1차 · 2차…)로 effective_from과 1:1인 표시용 이름이다.';


--
-- Name: COLUMN overseas_cp_rows.year; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cp_rows.year IS 'CP 계약 연도';


--
-- Name: COLUMN overseas_cp_rows.poc_type; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cp_rows.poc_type IS 'POC 구분(Type)';


--
-- Name: COLUMN overseas_cp_rows.poc_proj; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cp_rows.poc_proj IS '프로젝트명(Projects)';


--
-- Name: COLUMN overseas_cp_rows.poc_desc; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cp_rows.poc_desc IS 'POC Description';


--
-- Name: COLUMN overseas_cp_rows.title; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cp_rows.title IS '직급(Job Title)';


--
-- Name: COLUMN overseas_cp_rows.dedicated; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cp_rows.dedicated IS '전담(Dedicated) 인원';


--
-- Name: COLUMN overseas_cp_rows.common; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cp_rows.common IS '공통(Common) 인원';


--
-- Name: COLUMN overseas_cp_rows.man_month; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cp_rows.man_month IS '맨먼스(Man-month)';


--
-- Name: COLUMN overseas_cp_rows.cost_year; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cp_rows.cost_year IS '연간 비용(Cost Year)';


--
-- Name: COLUMN overseas_cp_rows.poc_cost_sum; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cp_rows.poc_cost_sum IS 'POC 비용 합계(각 행에 반복 저장)';


--
-- Name: COLUMN overseas_cp_rows.poc_mm_sum; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cp_rows.poc_mm_sum IS 'POC 맨먼스 합계(각 행에 반복 저장)';


--
-- Name: COLUMN overseas_cp_rows.poc_direct; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cp_rows.poc_direct IS 'POC Direct R&D(각 행에 반복 저장)';


--
-- Name: COLUMN overseas_cp_rows.poc_ovh; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cp_rows.poc_ovh IS 'POC Overhead(각 행에 반복 저장)';


--
-- Name: COLUMN overseas_cp_rows.poc_total; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cp_rows.poc_total IS 'POC Total(각 행에 반복 저장)';


--
-- Name: COLUMN overseas_cp_rows.source_file; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cp_rows.source_file IS '업로드한 원본 파일명';


--
-- Name: COLUMN overseas_cp_rows.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cp_rows.created_at IS '최초 입력 시각';


--
-- Name: COLUMN overseas_cp_rows.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cp_rows.updated_at IS '마지막 갱신 시각';


--
-- Name: COLUMN overseas_cp_rows.overhead_pct; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cp_rows.overhead_pct IS '② Overhead 비중(%). 세트 전체에 하나라 각 행에 반복 저장. NULL = 계약서에 없음 — 그때는 Overhead and markup을 다시 계산하지 않고 파일 값을 그대로 쓴다';


--
-- Name: COLUMN overseas_cp_rows.yyyymm; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_cp_rows.yyyymm IS '이 값이 적용되기 시작하는 편성 기준연월 YYYYMM 정수. 0 = 처음부터(이력이 생기기 전부터 쓰던 값)';


--
-- Name: overseas_cp_rows_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.overseas_cp_rows_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: overseas_cp_rows_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.overseas_cp_rows_id_seq OWNED BY public.overseas_cp_rows.id;


--
-- Name: overseas_fx_rule_overrides; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.overseas_fx_rule_overrides (
    id integer NOT NULL,
    yyyymm integer NOT NULL,
    rule character varying(10) NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_overseas_fx_rule_overrides_rule CHECK (((rule)::text = ANY ((ARRAY['avg'::character varying, 'last'::character varying])::text[]))),
    CONSTRAINT ck_overseas_fx_rule_overrides_yyyymm_format CHECK (((((yyyymm / 100) >= 2000) AND ((yyyymm / 100) <= 2999)) AND (((yyyymm % 100) >= 1) AND ((yyyymm % 100) <= 12))))
);


--
-- Name: TABLE overseas_fx_rule_overrides; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.overseas_fx_rule_overrides IS '해외연구소 환산 환율 기준의 월 단위 예외. 예외가 없는 달은 common_codes(OVERSEAS_FX_RULE/default)의 기본값을 쓴다.';


--
-- Name: COLUMN overseas_fx_rule_overrides.yyyymm; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_fx_rule_overrides.yyyymm IS '이 달만 기본값 대신 rule을 쓴다 — YYYYMM 6자리 정수';


--
-- Name: COLUMN overseas_fx_rule_overrides.rule; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_fx_rule_overrides.rule IS 'avg(월평균) | last(말일)';


--
-- Name: COLUMN overseas_fx_rule_overrides.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_fx_rule_overrides.created_at IS '결정된 시각';


--
-- Name: COLUMN overseas_fx_rule_overrides.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_fx_rule_overrides.updated_at IS '마지막 갱신 시각';


--
-- Name: overseas_fx_rule_overrides_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.overseas_fx_rule_overrides_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: overseas_fx_rule_overrides_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.overseas_fx_rule_overrides_id_seq OWNED BY public.overseas_fx_rule_overrides.id;


--
-- Name: overseas_lab_hr_metrics; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.overseas_lab_hr_metrics (
    id integer NOT NULL,
    year smallint NOT NULL,
    category character varying(20) NOT NULL,
    version_code character varying(10) NOT NULL,
    version_name character varying(100) NOT NULL,
    lab_name character varying(100) NOT NULL,
    sort_order smallint DEFAULT '0'::smallint NOT NULL,
    prev_year numeric(18,4),
    plan numeric(18,4),
    cur_year numeric(18,4),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    yyyymm integer NOT NULL,
    CONSTRAINT ck_overseas_lab_hr_metrics_yyyymm CHECK (((((yyyymm / 100) >= 2000) AND ((yyyymm / 100) <= 2999)) AND (((yyyymm % 100) >= 1) AND ((yyyymm % 100) <= 12))))
);


--
-- Name: TABLE overseas_lab_hr_metrics; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.overseas_lab_hr_metrics IS '해외연구소 연구소별 임금인상률 · 인력 기준값(버전 × 연구소 1행). category로 임금인상률 | 인력을 가르고, 버전 정보(년 · 월 · 버전코드 · 버전명)는 행마다 같이 싣는다.';


--
-- Name: COLUMN overseas_lab_hr_metrics.year; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_lab_hr_metrics.year IS '기준 연도 (2026)';


--
-- Name: COLUMN overseas_lab_hr_metrics.category; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_lab_hr_metrics.category IS '구분. common_codes(group_code=''OVERSEAS_LAB_HR_METRIC'')의 code 값 (wage_rate | headcount)';


--
-- Name: COLUMN overseas_lab_hr_metrics.version_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_lab_hr_metrics.version_code IS '차수 "V1", "V2" … 서버가 매긴다. 구분 · 연도마다 따로 세고 해가 바뀌면 V1부터 다시. (구분, 연도, 버전코드)가 같은 행들이 버전 하나다';


--
-- Name: COLUMN overseas_lab_hr_metrics.version_name; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_lab_hr_metrics.version_name IS '버전명 (사용자 입력)';


--
-- Name: COLUMN overseas_lab_hr_metrics.lab_name; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_lab_hr_metrics.lab_name IS '연구소명 (엑셀에 적힌 그대로, 연구소 목록과 대조하지 않는다)';


--
-- Name: COLUMN overseas_lab_hr_metrics.sort_order; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_lab_hr_metrics.sort_order IS '버전 안에서의 행 순서 (붙여넣은 순서)';


--
-- Name: COLUMN overseas_lab_hr_metrics.prev_year; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_lab_hr_metrics.prev_year IS '전년도 값 (임금인상률 % | 인력 명). 빈칸은 NULL';


--
-- Name: COLUMN overseas_lab_hr_metrics.plan; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_lab_hr_metrics.plan IS '경영계획 값 (임금인상률 % | 인력 명). 빈칸은 NULL';


--
-- Name: COLUMN overseas_lab_hr_metrics.cur_year; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_lab_hr_metrics.cur_year IS '당해년도 값 (임금인상률 % | 인력 명). 빈칸은 NULL';


--
-- Name: COLUMN overseas_lab_hr_metrics.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_lab_hr_metrics.created_at IS '등록일시';


--
-- Name: COLUMN overseas_lab_hr_metrics.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_lab_hr_metrics.updated_at IS '수정일시';


--
-- Name: COLUMN overseas_lab_hr_metrics.yyyymm; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_lab_hr_metrics.yyyymm IS '이 버전이 저장된 편성 기준연월 YYYYMM 정수. 이 달에만 고칠 수 있다';


--
-- Name: overseas_lab_hr_metrics_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.overseas_lab_hr_metrics_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: overseas_lab_hr_metrics_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.overseas_lab_hr_metrics_id_seq OWNED BY public.overseas_lab_hr_metrics.id;


--
-- Name: overseas_lab_revisions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.overseas_lab_revisions (
    id integer NOT NULL,
    lab_code character varying(10) NOT NULL,
    name character varying(50) NOT NULL,
    currency character varying(3) NOT NULL,
    is_active boolean NOT NULL,
    sort_order smallint NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    yyyymm integer NOT NULL,
    memo text DEFAULT ''::text NOT NULL,
    country character varying(20) DEFAULT ''::character varying NOT NULL,
    is_deleted boolean DEFAULT false NOT NULL,
    CONSTRAINT ck_overseas_lab_revisions_yyyymm CHECK (((yyyymm = 0) OR ((((yyyymm / 100) >= 2000) AND ((yyyymm / 100) <= 2999)) AND (((yyyymm % 100) >= 1) AND ((yyyymm % 100) <= 12)))))
);


--
-- Name: TABLE overseas_lab_revisions; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.overseas_lab_revisions IS '연구소 기준정보(이름·통화·사용여부·순서)의 시점별 이력. 어떤 버전을 볼 때 effective_from이 그 버전 시점 이하인 가장 최근 행의 값을 쓴다 — 기준정보를 바꿔도 지난 버전 숫자가 소급해서 바뀌지 않게 하려는 테이블.';


--
-- Name: COLUMN overseas_lab_revisions.lab_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_lab_revisions.lab_code IS '연구소 코드(overseas_labs.lab_code). 파트가 여러 개면 파트 전부에 같이 적용된다';


--
-- Name: COLUMN overseas_lab_revisions.name; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_lab_revisions.name IS '그 시점의 연구소명';


--
-- Name: COLUMN overseas_lab_revisions.currency; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_lab_revisions.currency IS '그 시점의 현지통화';


--
-- Name: COLUMN overseas_lab_revisions.is_active; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_lab_revisions.is_active IS '그 시점의 사용 여부';


--
-- Name: COLUMN overseas_lab_revisions.sort_order; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_lab_revisions.sort_order IS '그 시점의 표시 순서';


--
-- Name: COLUMN overseas_lab_revisions.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_lab_revisions.created_at IS '이 이력이 기록된 시각';


--
-- Name: COLUMN overseas_lab_revisions.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_lab_revisions.updated_at IS '마지막 갱신 시각';


--
-- Name: COLUMN overseas_lab_revisions.yyyymm; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_lab_revisions.yyyymm IS '이 값이 적용되기 시작하는 편성 기준연월 YYYYMM 정수. 0 = 처음부터(이력이 생기기 전부터 쓰던 값)';


--
-- Name: COLUMN overseas_lab_revisions.memo; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_lab_revisions.memo IS '그 시점의 메모';


--
-- Name: COLUMN overseas_lab_revisions.country; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_lab_revisions.country IS '그 시점의 소재 국가';


--
-- Name: COLUMN overseas_lab_revisions.is_deleted; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_lab_revisions.is_deleted IS '그 시점에 삭제된 연구소인가';


--
-- Name: overseas_lab_revisions_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.overseas_lab_revisions_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: overseas_lab_revisions_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.overseas_lab_revisions_id_seq OWNED BY public.overseas_lab_revisions.id;


--
-- Name: overseas_lab_sheets; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.overseas_lab_sheets (
    id integer NOT NULL,
    lab_code character varying(10) NOT NULL,
    sheet_key character varying(20) NOT NULL,
    sheet_order smallint DEFAULT '0'::smallint NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: TABLE overseas_lab_sheets; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.overseas_lab_sheets IS '연구소(lab_code)별 워크북 시트 구성(비용|증감분석|외주용역업체 등). 시트가 늘어도 행만 추가하면 된다.';


--
-- Name: COLUMN overseas_lab_sheets.lab_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_lab_sheets.lab_code IS 'overseas_labs.lab_code (파트 구분 없이 연구소 단위)';


--
-- Name: COLUMN overseas_lab_sheets.sheet_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_lab_sheets.sheet_key IS '시트 종류. common_codes(group_code=''OVERSEAS_SHEET_TYPE'')의 code 값 (cost|variance|vendor)';


--
-- Name: COLUMN overseas_lab_sheets.sheet_order; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_lab_sheets.sheet_order IS '그 연구소 안에서 시트 탭 표시 순서';


--
-- Name: COLUMN overseas_lab_sheets.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_lab_sheets.created_at IS '최초 입력 시각';


--
-- Name: COLUMN overseas_lab_sheets.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_lab_sheets.updated_at IS '마지막 갱신 시각';


--
-- Name: overseas_lab_sheets_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.overseas_lab_sheets_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: overseas_lab_sheets_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.overseas_lab_sheets_id_seq OWNED BY public.overseas_lab_sheets.id;


--
-- Name: overseas_labs; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.overseas_labs (
    id integer NOT NULL,
    pk character varying(20) NOT NULL,
    lab_code character varying(10) NOT NULL,
    part_code character varying(10),
    name character varying(50) NOT NULL,
    country character varying(20) NOT NULL,
    sort_order smallint DEFAULT '0'::smallint NOT NULL,
    currency character varying(3) DEFAULT 'USD'::character varying NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    memo text DEFAULT ''::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    is_deleted boolean DEFAULT false NOT NULL
);


--
-- Name: TABLE overseas_labs; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.overseas_labs IS '해외연구소·파트 기준정보(SARC는 CPU·GPU로 분리). 프론트 탭은 이 테이블을 lab_code로 묶어서 그린다.';


--
-- Name: COLUMN overseas_labs.pk; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_labs.pk IS '연구소 식별 키 ("SARC:CPU", "DSRA", ...). cost_entries 등의 scope_key로 쓰인다';


--
-- Name: COLUMN overseas_labs.lab_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_labs.lab_code IS '연구소 코드 ("SARC"). 워크북 1개 = lab_code 1개 — 프론트 탭은 이 값으로 묶는다';


--
-- Name: COLUMN overseas_labs.part_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_labs.part_code IS '파트 코드 ("CPU" | "GPU"), 없으면 NULL';


--
-- Name: COLUMN overseas_labs.name; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_labs.name IS '연구소명';


--
-- Name: COLUMN overseas_labs.country; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_labs.country IS '소재 국가';


--
-- Name: COLUMN overseas_labs.sort_order; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_labs.sort_order IS '탭·집계표 표시 순서(lab_code 단위, 같은 lab_code의 파트들은 같은 값)';


--
-- Name: COLUMN overseas_labs.currency; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_labs.currency IS '현지통화 (연구소 기준정보 편집 화면에서 변경 가능, 기본은 국가별 통화)';


--
-- Name: COLUMN overseas_labs.is_active; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_labs.is_active IS '사용 여부. false면 취합·집계표·증감분석 화면에서 숨기지만 기존 데이터는 보존';


--
-- Name: COLUMN overseas_labs.memo; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_labs.memo IS '메모 (연구소 목록 화면에서 입력, 계산에 쓰이지 않음, 시점 이력 없음)';


--
-- Name: COLUMN overseas_labs.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_labs.created_at IS '최초 입력 시각';


--
-- Name: COLUMN overseas_labs.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_labs.updated_at IS '마지막 갱신 시각';


--
-- Name: COLUMN overseas_labs.is_deleted; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_labs.is_deleted IS '삭제됨. 행은 지우지 않는다 — 지난 달 기준정보를 조회하면 삭제 전 값이 나와야 한다';


--
-- Name: overseas_labs_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.overseas_labs_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: overseas_labs_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.overseas_labs_id_seq OWNED BY public.overseas_labs.id;


--
-- Name: overseas_reason_rows; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.overseas_reason_rows (
    id integer NOT NULL,
    lab_code character varying(10) NOT NULL,
    version_type character varying(10) NOT NULL,
    category_key character varying(40) NOT NULL,
    block character varying(1) NOT NULL,
    mon_label character varying(10) NOT NULL,
    plan_value numeric(14,2) NOT NULL,
    prev_value numeric(14,2) NOT NULL,
    cur_value numeric(14,2) NOT NULL,
    diff_plan numeric(14,2) NOT NULL,
    diff_prev numeric(14,2) NOT NULL,
    remark_plan character varying(500) NOT NULL,
    remark_prev character varying(500) NOT NULL,
    prev_label character varying(20) NOT NULL,
    cur_label character varying(20) NOT NULL,
    source_file character varying(255) NOT NULL,
    uploaded_at timestamp with time zone DEFAULT now() NOT NULL,
    yyyymm integer NOT NULL,
    scenario_code character varying(10) DEFAULT 'ORG'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    account_key character varying(32) DEFAULT 'overseas'::character varying NOT NULL,
    CONSTRAINT ck_overseas_reason_rows_scenario_code CHECK (((scenario_code)::text ~ '^(ORG|SV(0[1-9]|[1-9][0-9]))$'::text)),
    CONSTRAINT ck_overseas_reason_rows_version_type CHECK (((version_type)::text = ANY ((ARRAY['forecast'::character varying, 'actual'::character varying])::text[]))),
    CONSTRAINT ck_overseas_reason_rows_yyyymm_format CHECK (((((yyyymm / 100) >= 2000) AND ((yyyymm / 100) <= 2999)) AND (((yyyymm % 100) >= 1) AND ((yyyymm % 100) <= 12))))
);


--
-- Name: TABLE overseas_reason_rows; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.overseas_reason_rows IS '해외연구소 증감사유 업로드(연구소×버전×비용항목×구간). PLAN·전기·당기 비교값과 사유 텍스트.';


--
-- Name: COLUMN overseas_reason_rows.lab_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_reason_rows.lab_code IS '연구소 코드(overseas_labs.lab_code, 파트 없이 — SARC는 CPU+GPU 합계)';


--
-- Name: COLUMN overseas_reason_rows.version_type; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_reason_rows.version_type IS 'forecast(속보) | actual(실적)';


--
-- Name: COLUMN overseas_reason_rows.category_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_reason_rows.category_key IS '비용항목 키';


--
-- Name: COLUMN overseas_reason_rows.block; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_reason_rows.block IS 'y(연간 블록) | m(월별 블록)';


--
-- Name: COLUMN overseas_reason_rows.mon_label; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_reason_rows.mon_label IS '월별 블록일 때의 월 라벨(파일 머리글 원문)';


--
-- Name: COLUMN overseas_reason_rows.plan_value; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_reason_rows.plan_value IS 'PLAN 값';


--
-- Name: COLUMN overseas_reason_rows.prev_value; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_reason_rows.prev_value IS '전기 값';


--
-- Name: COLUMN overseas_reason_rows.cur_value; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_reason_rows.cur_value IS '당기 값';


--
-- Name: COLUMN overseas_reason_rows.diff_plan; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_reason_rows.diff_plan IS '당기 - PLAN';


--
-- Name: COLUMN overseas_reason_rows.diff_prev; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_reason_rows.diff_prev IS '당기 - 전기';


--
-- Name: COLUMN overseas_reason_rows.remark_plan; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_reason_rows.remark_plan IS 'vs PLAN 사유';


--
-- Name: COLUMN overseas_reason_rows.remark_prev; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_reason_rows.remark_prev IS 'vs 전기 사유';


--
-- Name: COLUMN overseas_reason_rows.prev_label; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_reason_rows.prev_label IS '전기 열 머리글 원문(예: ''M2608A'')';


--
-- Name: COLUMN overseas_reason_rows.cur_label; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_reason_rows.cur_label IS '당기 열 머리글 원문(예: ''M2609A'')';


--
-- Name: COLUMN overseas_reason_rows.source_file; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_reason_rows.source_file IS '업로드한 원본 파일명';


--
-- Name: COLUMN overseas_reason_rows.yyyymm; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_reason_rows.yyyymm IS '이 회신이 속한 편성 기준연월 "YYYYMM"(cost_entries.yyyymm과 같은 기준)';


--
-- Name: COLUMN overseas_reason_rows.scenario_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_reason_rows.scenario_code IS 'A(원본 — 연구소가 올린 값) | B · C · D …(시뮬레이션 버전, cost_entries.scenario_code와 같은 코드)';


--
-- Name: COLUMN overseas_reason_rows.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_reason_rows.created_at IS '최초 입력 시각';


--
-- Name: COLUMN overseas_reason_rows.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_reason_rows.updated_at IS '마지막 갱신 시각';


--
-- Name: COLUMN overseas_reason_rows.account_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_reason_rows.account_key IS 'accounts.key — 늘 overseas. cost_scenarios를 가리키는 FK의 한 칸';


--
-- Name: overseas_reason_rows_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.overseas_reason_rows_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: overseas_reason_rows_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.overseas_reason_rows_id_seq OWNED BY public.overseas_reason_rows.id;


--
-- Name: overseas_vendor_row_details; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.overseas_vendor_row_details (
    id integer NOT NULL,
    vendor_row_id integer NOT NULL,
    year smallint NOT NULL,
    month smallint NOT NULL,
    amount numeric(14,2) DEFAULT '0'::numeric NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_overseas_vendor_row_details_month CHECK (((month >= 1) AND (month <= 12)))
);


--
-- Name: TABLE overseas_vendor_row_details; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.overseas_vendor_row_details IS '외주용역 행별 월 금액(월 1행). 마스터는 overseas_vendor_rows.';


--
-- Name: COLUMN overseas_vendor_row_details.vendor_row_id; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_vendor_row_details.vendor_row_id IS 'overseas_vendor_rows.id (행 삭제 시 월 금액도 같이 삭제)';


--
-- Name: COLUMN overseas_vendor_row_details.year; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_vendor_row_details.year IS '이 금액이 속한 연도';


--
-- Name: COLUMN overseas_vendor_row_details.month; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_vendor_row_details.month IS '월(1~12)';


--
-- Name: COLUMN overseas_vendor_row_details.amount; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_vendor_row_details.amount IS '금액';


--
-- Name: COLUMN overseas_vendor_row_details.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_vendor_row_details.created_at IS '최초 입력 시각';


--
-- Name: COLUMN overseas_vendor_row_details.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_vendor_row_details.updated_at IS '마지막 갱신 시각';


--
-- Name: overseas_vendor_row_details_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.overseas_vendor_row_details_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: overseas_vendor_row_details_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.overseas_vendor_row_details_id_seq OWNED BY public.overseas_vendor_row_details.id;


--
-- Name: overseas_vendor_rows; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.overseas_vendor_rows (
    id integer NOT NULL,
    lab_code character varying(10) NOT NULL,
    version_type character varying(10) NOT NULL,
    row_no smallint NOT NULL,
    category character varying(50) DEFAULT ''::character varying NOT NULL,
    project character varying(100) DEFAULT ''::character varying NOT NULL,
    company character varying(100) DEFAULT ''::character varying NOT NULL,
    description character varying(500) DEFAULT ''::character varying NOT NULL,
    source_file character varying(255) DEFAULT ''::character varying NOT NULL,
    uploaded_at timestamp with time zone DEFAULT now() NOT NULL,
    yyyymm integer NOT NULL,
    scenario_code character varying(10) DEFAULT 'ORG'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    account_key character varying(32) DEFAULT 'overseas'::character varying NOT NULL,
    CONSTRAINT ck_overseas_vendor_rows_scenario_code CHECK (((scenario_code)::text ~ '^(ORG|SV(0[1-9]|[1-9][0-9]))$'::text)),
    CONSTRAINT ck_overseas_vendor_rows_version_type CHECK (((version_type)::text = ANY ((ARRAY['forecast'::character varying, 'actual'::character varying])::text[]))),
    CONSTRAINT ck_overseas_vendor_rows_yyyymm_format CHECK (((((yyyymm / 100) >= 2000) AND ((yyyymm / 100) <= 2999)) AND (((yyyymm % 100) >= 1) AND ((yyyymm % 100) <= 12))))
);


--
-- Name: TABLE overseas_vendor_rows; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.overseas_vendor_rows IS '해외연구소 외주용역 업로드(연구소×버전×행). 월별 금액은 overseas_vendor_row_details 참조.';


--
-- Name: COLUMN overseas_vendor_rows.lab_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_vendor_rows.lab_code IS '연구소 코드(overseas_labs.lab_code, 파트 없이 — SARC는 CPU+GPU 합계)';


--
-- Name: COLUMN overseas_vendor_rows.version_type; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_vendor_rows.version_type IS 'forecast(속보) | actual(실적)';


--
-- Name: COLUMN overseas_vendor_rows.row_no; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_vendor_rows.row_no IS '업로드한 시트 안에서의 행 순서(1부터)';


--
-- Name: COLUMN overseas_vendor_rows.category; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_vendor_rows.category IS 'Category(외주용역 구분)';


--
-- Name: COLUMN overseas_vendor_rows.project; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_vendor_rows.project IS 'Project name(과제명)';


--
-- Name: COLUMN overseas_vendor_rows.company; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_vendor_rows.company IS 'Company / Institution(업체·기관명)';


--
-- Name: COLUMN overseas_vendor_rows.description; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_vendor_rows.description IS 'Description / Purpose(내용·목적)';


--
-- Name: COLUMN overseas_vendor_rows.source_file; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_vendor_rows.source_file IS '업로드한 원본 파일명';


--
-- Name: COLUMN overseas_vendor_rows.yyyymm; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_vendor_rows.yyyymm IS '이 회신이 속한 편성 기준연월 "YYYYMM"(cost_entries.yyyymm과 같은 기준)';


--
-- Name: COLUMN overseas_vendor_rows.scenario_code; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_vendor_rows.scenario_code IS 'A(원본 — 연구소가 올린 값) | B · C · D …(시뮬레이션 버전, cost_entries.scenario_code와 같은 코드)';


--
-- Name: COLUMN overseas_vendor_rows.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_vendor_rows.created_at IS '최초 입력 시각';


--
-- Name: COLUMN overseas_vendor_rows.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_vendor_rows.updated_at IS '마지막 갱신 시각';


--
-- Name: COLUMN overseas_vendor_rows.account_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.overseas_vendor_rows.account_key IS 'accounts.key — 늘 overseas. cost_scenarios를 가리키는 FK의 한 칸';


--
-- Name: overseas_vendor_rows_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.overseas_vendor_rows_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: overseas_vendor_rows_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.overseas_vendor_rows_id_seq OWNED BY public.overseas_vendor_rows.id;


--
-- Name: row_aliases; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.row_aliases (
    id integer NOT NULL,
    alias_norm character varying(100) NOT NULL,
    alias_label character varying(100) NOT NULL,
    target_kind character varying(12) NOT NULL,
    target_key character varying(100) DEFAULT ''::character varying NOT NULL,
    target_label character varying(100) DEFAULT ''::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    account_key character varying(30) NOT NULL,
    CONSTRAINT ck_overseas_row_aliases_target_kind CHECK (((target_kind)::text = ANY ((ARRAY['category'::character varying, 'extra_row'::character varying, 'distinct'::character varying])::text[])))
);


--
-- Name: TABLE row_aliases; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.row_aliases IS '업로드 파일의 행 이름 → 이미 있는 행 매핑(사람이 확인한 결과). target_kind=category(고정 계정) | extra_row(추가 행) | distinct(별개 행이라고 답함).';


--
-- Name: COLUMN row_aliases.alias_norm; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.row_aliases.alias_norm IS '파일에 적혀 온 이름을 정규화한 값(공백·기호 제거 + 소문자). 계정과 묶여 매칭 키가 된다';


--
-- Name: COLUMN row_aliases.alias_label; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.row_aliases.alias_label IS '파일에 적혀 온 이름 원문(보관용 — 어떤 표기에 답한 건지 되짚을 때)';


--
-- Name: COLUMN row_aliases.target_kind; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.row_aliases.target_kind IS 'category(고정 계정과 같은 행) | extra_row(이미 있는 추가 행과 같은 행) | distinct(별개 행)';


--
-- Name: COLUMN row_aliases.target_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.row_aliases.target_key IS 'category면 비용항목 키(travel 등), extra_row면 정식 이름의 정규화값. distinct면 빈 값';


--
-- Name: COLUMN row_aliases.target_label; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.row_aliases.target_label IS '합쳐 넣을 정식 이름(화면·집계에서 쓰는 이름). distinct면 빈 값';


--
-- Name: COLUMN row_aliases.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.row_aliases.created_at IS '처음 답한 시각';


--
-- Name: COLUMN row_aliases.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.row_aliases.updated_at IS '답을 바꿔서 덮어쓴 시각';


--
-- Name: COLUMN row_aliases.account_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.row_aliases.account_key IS '비용계정 키(accounts.key). 이 테이블은 전 계정 공용이라 계정을 명시해야 한다 — 기본값을 두지 않는 이유는 새 계정이 ''overseas''를 조용히 물려받는 것을 막기 위함이다';


--
-- Name: row_aliases_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.row_aliases_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: row_aliases_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.row_aliases_id_seq OWNED BY public.row_aliases.id;


--
-- Name: sheet_rows; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.sheet_rows (
    id integer NOT NULL,
    account_key character varying(32) NOT NULL,
    scope_key character varying(40) NOT NULL,
    version character varying(10) NOT NULL,
    sheet_key character varying(20) NOT NULL,
    row_key character varying(40) NOT NULL,
    sort_order smallint DEFAULT '0'::smallint NOT NULL,
    data jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);


--
-- Name: TABLE sheet_rows; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.sheet_rows IS '열 구성이 아직 확정되지 않은 새 시트의 원본 행(JSON) 보관소. 19개 계정이 공유. 구성이 확정되면 전용 테이블로 옮긴다(외주용역 → overseas_vendor_rows).';


--
-- Name: COLUMN sheet_rows.account_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.sheet_rows.account_key IS 'accounts.key';


--
-- Name: COLUMN sheet_rows.scope_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.sheet_rows.scope_key IS '계정 안에서의 행 단위 식별자 (해외연구소는 연구소 pk)';


--
-- Name: COLUMN sheet_rows.version; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.sheet_rows.version IS 'cur | prev | prior | plan';


--
-- Name: COLUMN sheet_rows.sheet_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.sheet_rows.sheet_key IS '시트 종류 (해외연구소는 variance|vendor 등)';


--
-- Name: COLUMN sheet_rows.row_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.sheet_rows.row_key IS '시트 안에서의 행 식별자 (업로드 시 행 순서 등)';


--
-- Name: COLUMN sheet_rows.sort_order; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.sheet_rows.sort_order IS '시트 내 표시 순서';


--
-- Name: COLUMN sheet_rows.data; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.sheet_rows.data IS '열이름 -> 값. 열 구조가 확정되지 않아 구조화 테이블 대신 JSON으로 보관';


--
-- Name: COLUMN sheet_rows.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.sheet_rows.created_at IS '최초 입력 시각';


--
-- Name: COLUMN sheet_rows.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.sheet_rows.updated_at IS '마지막 갱신 시각';


--
-- Name: sheet_rows_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.sheet_rows_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: sheet_rows_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.sheet_rows_id_seq OWNED BY public.sheet_rows.id;


--
-- Name: text_translations; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.text_translations (
    id integer NOT NULL,
    source_hash character varying(64) NOT NULL,
    source_text character varying(600) NOT NULL,
    ko_text character varying(600) NOT NULL,
    engine character varying(40) DEFAULT ''::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    guide_hash character varying(16) DEFAULT ''::character varying NOT NULL
);


--
-- Name: TABLE text_translations; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.text_translations IS '해외연구소 증감사유 영문 원문 → 한국어 번역 캐시(정규화한 원문 해시로 식별, 원문 같이 보관).';


--
-- Name: COLUMN text_translations.source_hash; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.text_translations.source_hash IS '정규화(연속 공백 1칸)한 원문의 SHA-256 16진 문자열 — 같은 문장을 두 번 번역하지 않게 하는 키';


--
-- Name: COLUMN text_translations.source_text; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.text_translations.source_text IS '정규화한 영문 원문(보관용). 번역이 이상할 때 되짚는 근거';


--
-- Name: COLUMN text_translations.ko_text; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.text_translations.ko_text IS '한국어 번역문(보고용 명사형 간결체)';


--
-- Name: COLUMN text_translations.engine; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.text_translations.engine IS '번역한 모델("gemini:gemini-3.5-flash-lite" 등). 모델을 바꾼 뒤 옛 번역을 구분·재번역할 때 쓴다';


--
-- Name: COLUMN text_translations.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.text_translations.created_at IS '처음 번역한 시각';


--
-- Name: COLUMN text_translations.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.text_translations.updated_at IS '다시 번역해서 덮어쓴 시각';


--
-- Name: COLUMN text_translations.guide_hash; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.text_translations.guide_hash IS '이 번역에 적용된 번역 지침(guidelines, applies_to=''translate'')의 지문. 빈 문자열이면 지침 없이 번역한 것이다.
왜 필요한가: 캐시는 원문 해시로만 찾으므로 담당자가 번역 지침을 바꿔도("Headcount는 인원으로 써") 이미 캐시된 번역은 옛 규칙 그대로 계속 나온다 — 지침을 등록했는데 번역이 안 바뀌는 걸 담당자는 기능이 안 되는 것으로 읽는다. 조회할 때 이 값이 지금 지침과 다르면 캐시를 못 쓴 것으로 보고 다시 번역해 덮어쓴다(원문 1건 = 번역 1개는 그대로 유지한다)';


--
-- Name: text_translations_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.text_translations_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: text_translations_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.text_translations_id_seq OWNED BY public.text_translations.id;


--
-- Name: v_cost_entries_final; Type: VIEW; Schema: public; Owner: -
--

CREATE VIEW public.v_cost_entries_final AS
 SELECT t.id,
    t.yyyymm,
    t.account_key,
    t.scope_code,
    t.version_type,
    t.category_code,
    t.label,
    t.label_en,
    t.anchor_key,
    t.updated_at,
    t.created_at,
    t.is_derived,
    t.formula,
    t.memo,
    t.scenario_code
   FROM (public.cost_entries t
     JOIN public.cost_scenarios s USING (account_key, yyyymm, version_type, scenario_code))
  WHERE s.is_final;


--
-- Name: VIEW v_cost_entries_final; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON VIEW public.v_cost_entries_final IS 'cost_entries 중 그 달 최종 시나리오(cost_scenarios.is_final)의 행만';


--
-- Name: v_overseas_reason_rows_final; Type: VIEW; Schema: public; Owner: -
--

CREATE VIEW public.v_overseas_reason_rows_final AS
 SELECT t.id,
    t.lab_code,
    t.version_type,
    t.category_key,
    t.block,
    t.mon_label,
    t.plan_value,
    t.prev_value,
    t.cur_value,
    t.diff_plan,
    t.diff_prev,
    t.remark_plan,
    t.remark_prev,
    t.prev_label,
    t.cur_label,
    t.source_file,
    t.uploaded_at,
    t.yyyymm,
    t.scenario_code,
    t.created_at,
    t.updated_at,
    t.account_key
   FROM (public.overseas_reason_rows t
     JOIN public.cost_scenarios s USING (account_key, yyyymm, version_type, scenario_code))
  WHERE s.is_final;


--
-- Name: VIEW v_overseas_reason_rows_final; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON VIEW public.v_overseas_reason_rows_final IS 'overseas_reason_rows 중 그 달 최종 시나리오(cost_scenarios.is_final)의 행만';


--
-- Name: v_overseas_vendor_rows_final; Type: VIEW; Schema: public; Owner: -
--

CREATE VIEW public.v_overseas_vendor_rows_final AS
 SELECT t.id,
    t.lab_code,
    t.version_type,
    t.row_no,
    t.category,
    t.project,
    t.company,
    t.description,
    t.source_file,
    t.uploaded_at,
    t.yyyymm,
    t.scenario_code,
    t.created_at,
    t.updated_at,
    t.account_key
   FROM (public.overseas_vendor_rows t
     JOIN public.cost_scenarios s USING (account_key, yyyymm, version_type, scenario_code))
  WHERE s.is_final;


--
-- Name: VIEW v_overseas_vendor_rows_final; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON VIEW public.v_overseas_vendor_rows_final IS 'overseas_vendor_rows 중 그 달 최종 시나리오(cost_scenarios.is_final)의 행만';


--
-- Name: variance_drivers; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.variance_drivers (
    id integer NOT NULL,
    version_type character varying(10) NOT NULL,
    lab_scope character varying(20) DEFAULT 'ALL'::character varying NOT NULL,
    driver_key character varying(40) NOT NULL,
    title character varying(100) NOT NULL,
    target_key character varying(40) NOT NULL,
    factors jsonb NOT NULL,
    requested_text character varying(500) DEFAULT ''::character varying NOT NULL,
    carry_over boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    account_key character varying(30) NOT NULL,
    yyyymm integer NOT NULL,
    CONSTRAINT ck_overseas_variance_drivers_version_type CHECK (((version_type)::text = ANY ((ARRAY['forecast'::character varying, 'actual'::character varying])::text[]))),
    CONSTRAINT ck_variance_drivers_yyyymm_format CHECK (((((yyyymm / 100) >= 2000) AND ((yyyymm / 100) <= 2999)) AND (((yyyymm % 100) >= 1) AND ((yyyymm % 100) <= 12))))
);


--
-- Name: TABLE variance_drivers; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.variance_drivers IS '증감분석 화면에 AI가 덧붙인 증감 동인 분해 표. carry_over=True면 다음 버전에도 따라온다. 금액이 아니라 계산식(factors)만 담아 원본이 바뀌면 같이 바뀐다.';


--
-- Name: COLUMN variance_drivers.version_type; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.variance_drivers.version_type IS 'forecast(속보) | actual(실적)';


--
-- Name: COLUMN variance_drivers.lab_scope; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.variance_drivers.lab_scope IS '연구소 범위("ALL" | 연구소 코드 | pk)';


--
-- Name: COLUMN variance_drivers.driver_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.variance_drivers.driver_key IS '표 식별 키(같은 버전 안에서 유일). 예: "labor_hc_rate"';


--
-- Name: COLUMN variance_drivers.title; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.variance_drivers.title IS '표 제목("인건비 동인 — 인력수 × 인당 단가")';


--
-- Name: COLUMN variance_drivers.target_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.variance_drivers.target_key IS '분해 대상 비용항목 키(labor 등). 이 행 아래에 표를 붙인다';


--
-- Name: COLUMN variance_drivers.factors; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.variance_drivers.factors IS '동인 행 목록. [{"label":"인력수","op":"ref","operands":["hc"],"unit":"hc"}, {"label":"인당 단가","op":"div_elementwise","operands":["labor","hc"],"unit":"krw"}]';


--
-- Name: COLUMN variance_drivers.requested_text; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.variance_drivers.requested_text IS '담당자가 요청한 원문 문장. 나중에 이 표가 왜 생겼는지 되짚는 근거';


--
-- Name: COLUMN variance_drivers.carry_over; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.variance_drivers.carry_over IS 'True면 "다음 버전에도?"에 승인한 표 — 이후 버전 조회에도 따라온다';


--
-- Name: COLUMN variance_drivers.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.variance_drivers.created_at IS '표를 붙인 시각';


--
-- Name: COLUMN variance_drivers.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.variance_drivers.updated_at IS '마지막 갱신 시각';


--
-- Name: COLUMN variance_drivers.account_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.variance_drivers.account_key IS '비용계정 키(accounts.key). 이 테이블은 전 계정 공용이라 계정을 명시해야 한다 — 기본값을 두지 않는 이유는 새 계정이 ''overseas''를 조용히 물려받는 것을 막기 위함이다';


--
-- Name: COLUMN variance_drivers.yyyymm; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.variance_drivers.yyyymm IS '이 표를 붙인 편성 기준연월 YYYYMM 6자리 정수 (예: 202609)';


--
-- Name: variance_drivers_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.variance_drivers_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: variance_drivers_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.variance_drivers_id_seq OWNED BY public.variance_drivers.id;


--
-- Name: variance_reasons; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.variance_reasons (
    id integer NOT NULL,
    version_type character varying(10) NOT NULL,
    stage character varying(8) DEFAULT ''::character varying NOT NULL,
    base_version character varying(10) NOT NULL,
    period character varying(4) NOT NULL,
    lab_scope character varying(20) NOT NULL,
    category_key character varying(40) NOT NULL,
    source_text text DEFAULT ''::text NOT NULL,
    source_ko text DEFAULT ''::text NOT NULL,
    ai_draft text DEFAULT ''::text NOT NULL,
    reason_text text DEFAULT ''::text NOT NULL,
    saved_diff numeric(18,2),
    needs_recheck boolean DEFAULT false NOT NULL,
    saved_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    account_key character varying(30) NOT NULL,
    yyyymm integer NOT NULL,
    CONSTRAINT ck_overseas_variance_reasons_base_version CHECK (((base_version)::text = ANY ((ARRAY['prev'::character varying, 'prior'::character varying, 'plan'::character varying])::text[]))),
    CONSTRAINT ck_overseas_variance_reasons_stage CHECK (((stage)::text = ANY ((ARRAY[''::character varying, 'first'::character varying, 'second'::character varying])::text[]))),
    CONSTRAINT ck_overseas_variance_reasons_version_type CHECK (((version_type)::text = ANY ((ARRAY['forecast'::character varying, 'actual'::character varying])::text[]))),
    CONSTRAINT ck_variance_reasons_yyyymm_format CHECK (((((yyyymm / 100) >= 2000) AND ((yyyymm / 100) <= 2999)) AND (((yyyymm % 100) >= 1) AND ((yyyymm % 100) <= 12))))
);


--
-- Name: TABLE variance_reasons; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.variance_reasons IS '증감분석 증감사유 한 칸의 전체 상태(회신 원문·번역·AI 초안·확정 문장). 저장 시점 증감액(saved_diff)을 같이 남겨 재업로드로 금액이 바뀌면 needs_recheck로 ''재확인 필요''를 띄운다.';


--
-- Name: COLUMN variance_reasons.version_type; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.variance_reasons.version_type IS 'forecast(속보) | actual(실적) — versions.version_type과 같은 값';


--
-- Name: COLUMN variance_reasons.stage; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.variance_reasons.stage IS '실적 분석 단계: first(1차 ERP 약식) | second(2차 PL). 속보는 빈 문자열';


--
-- Name: COLUMN variance_reasons.base_version; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.variance_reasons.base_version IS '비교 기준: prev(전실행) | prior(전년) | plan(경영계획)';


--
-- Name: COLUMN variance_reasons.period; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.variance_reasons.period IS '기간: y(연간) | q1~q4 | m1~m12';


--
-- Name: COLUMN variance_reasons.lab_scope; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.variance_reasons.lab_scope IS '화면에서 고른 연구소 범위. "ALL"(전체) | 연구소 코드 | 연구소 pk("SARC:CPU")';


--
-- Name: COLUMN variance_reasons.category_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.variance_reasons.category_key IS '비용항목 키(labor · travel · tot ...)';


--
-- Name: COLUMN variance_reasons.source_text; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.variance_reasons.source_text IS '연구소가 써 보낸 회신 원문(보통 영문). 번역·초안의 근거라 지우지 않고 같이 남긴다';


--
-- Name: COLUMN variance_reasons.source_ko; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.variance_reasons.source_ko IS '회신 원문의 한국어 번역(overseas_reason_translations와 같은 규칙)';


--
-- Name: COLUMN variance_reasons.ai_draft; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.variance_reasons.ai_draft IS '번역 + 증감 숫자로 AI가 만든 보고용 사유 초안';


--
-- Name: COLUMN variance_reasons.reason_text; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.variance_reasons.reason_text IS '담당자가 고쳐서 [저장]한 확정 사유. 보고서에 실리는 문장이다';


--
-- Name: COLUMN variance_reasons.saved_diff; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.variance_reasons.saved_diff IS '[저장] 시점의 증감액(원). 지금 증감액과 다르면 재업로드로 금액이 바뀐 것이라 needs_recheck를 켠다';


--
-- Name: COLUMN variance_reasons.needs_recheck; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.variance_reasons.needs_recheck IS 'True면 저장 뒤 금액이 바뀌었다는 뜻 — 화면에 "재확인 필요"로 표시한다(사유는 유지)';


--
-- Name: COLUMN variance_reasons.saved_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.variance_reasons.saved_at IS '[저장]을 누른 시각. 초안만 있으면 NULL';


--
-- Name: COLUMN variance_reasons.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.variance_reasons.created_at IS '이 칸이 처음 생긴 시각';


--
-- Name: COLUMN variance_reasons.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.variance_reasons.updated_at IS '마지막 갱신 시각';


--
-- Name: COLUMN variance_reasons.account_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.variance_reasons.account_key IS '비용계정 키(accounts.key). 이 테이블은 전 계정 공용이라 계정을 명시해야 한다 — 기본값을 두지 않는 이유는 새 계정이 ''overseas''를 조용히 물려받는 것을 막기 위함이다';


--
-- Name: COLUMN variance_reasons.yyyymm; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.variance_reasons.yyyymm IS '편성 기준연월 YYYYMM 6자리 정수 (예: 202609)';


--
-- Name: variance_reasons_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.variance_reasons_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: variance_reasons_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.variance_reasons_id_seq OWNED BY public.variance_reasons.id;


--
-- Name: version_account_status; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.version_account_status (
    id integer NOT NULL,
    version_id integer NOT NULL,
    account_key character varying(32) NOT NULL,
    status character varying(10) DEFAULT 'drafting'::character varying NOT NULL,
    confirmed_at timestamp with time zone,
    note character varying(200) DEFAULT ''::character varying NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    locked_at timestamp with time zone,
    locked_note character varying(100) DEFAULT ''::character varying NOT NULL,
    CONSTRAINT ck_version_account_status_status CHECK (((status)::text = ANY ((ARRAY['drafting'::character varying, 'done'::character varying])::text[])))
);


--
-- Name: TABLE version_account_status; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.version_account_status IS '버전×계정의 계정 확정 상태·확정 일시·확정 당시 단서(note). 행이 없으면 작성 중.';


--
-- Name: COLUMN version_account_status.version_id; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.version_account_status.version_id IS 'versions.id (버전을 지우면 계정 상태도 같이 지운다)';


--
-- Name: COLUMN version_account_status.account_key; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.version_account_status.account_key IS 'accounts.key (overseas, dep, outsource ...)';


--
-- Name: COLUMN version_account_status.status; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.version_account_status.status IS 'drafting(작성 중) | done(완료)';


--
-- Name: COLUMN version_account_status.confirmed_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.version_account_status.confirmed_at IS '완료로 바꾼 시각. 작성중으로 되돌리면 NULL로 지운다';


--
-- Name: COLUMN version_account_status.note; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.version_account_status.note IS '확정 당시 단서("미업로드 2개 포함 확정" 등). 작성중으로 되돌리면 비운다';


--
-- Name: COLUMN version_account_status.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.version_account_status.updated_at IS '마지막 갱신 시각';


--
-- Name: COLUMN version_account_status.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.version_account_status.created_at IS '최초 입력 시각';


--
-- Name: COLUMN version_account_status.locked_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.version_account_status.locked_at IS '전실행 잠금 시각(다음 버전 업로드 반영 시). 이후 이 버전 값은 고칠 수 없다. 풀지 않는다';


--
-- Name: COLUMN version_account_status.locked_note; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.version_account_status.locked_note IS '무엇 때문에 잠겼나("26.11 속보 업로드")';


--
-- Name: version_account_status_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.version_account_status_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: version_account_status_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.version_account_status_id_seq OWNED BY public.version_account_status.id;


--
-- Name: versions; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.versions (
    id integer NOT NULL,
    version_type character varying(10) NOT NULL,
    status character varying(12) DEFAULT 'drafting'::character varying NOT NULL,
    confirmed_at date,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    reopened_at date,
    yyyymm integer NOT NULL,
    CONSTRAINT ck_versions_yyyymm_format CHECK (((((yyyymm / 100) >= 2000) AND ((yyyymm / 100) <= 2999)) AND (((yyyymm % 100) >= 1) AND ((yyyymm % 100) <= 12))))
);


--
-- Name: TABLE versions; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON TABLE public.versions IS '연월×속보/실적(forecast/actual) 진행 상태. 기준정보 › 경영계획 연간 달력에 쓰인다. 열지 않은 연월은 행이 없다(=예정).';


--
-- Name: COLUMN versions.version_type; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.versions.version_type IS 'forecast(속보) | actual(실적)';


--
-- Name: COLUMN versions.status; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.versions.status IS '진행 상태. common_codes(group_code=''VERSION_STATUS'')의 code 값(drafting|done)';


--
-- Name: COLUMN versions.confirmed_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.versions.confirmed_at IS '완료(확정) 처리일';


--
-- Name: COLUMN versions.created_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.versions.created_at IS '생성 시각';


--
-- Name: COLUMN versions.updated_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.versions.updated_at IS '마지막 갱신 시각';


--
-- Name: COLUMN versions.reopened_at; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.versions.reopened_at IS '완료됐다가 작성 중으로 돌아간 날 (마지막 한 번)';


--
-- Name: COLUMN versions.yyyymm; Type: COMMENT; Schema: public; Owner: -
--

COMMENT ON COLUMN public.versions.yyyymm IS '대상 연월 YYYYMM 6자리 정수 (예: 202611)';


--
-- Name: versions_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.versions_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: versions_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.versions_id_seq OWNED BY public.versions.id;


--
-- Name: account_progress id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.account_progress ALTER COLUMN id SET DEFAULT nextval('public.account_progress_id_seq'::regclass);


--
-- Name: account_steps id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.account_steps ALTER COLUMN id SET DEFAULT nextval('public.account_steps_id_seq'::regclass);


--
-- Name: accounts id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.accounts ALTER COLUMN id SET DEFAULT nextval('public.accounts_id_seq'::regclass);


--
-- Name: anomaly_rule_logs id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.anomaly_rule_logs ALTER COLUMN id SET DEFAULT nextval('public.anomaly_rule_logs_id_seq'::regclass);


--
-- Name: anomaly_rules id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.anomaly_rules ALTER COLUMN id SET DEFAULT nextval('public.anomaly_rules_id_seq'::regclass);


--
-- Name: carry_defs id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.carry_defs ALTER COLUMN id SET DEFAULT nextval('public.carry_defs_id_seq'::regclass);


--
-- Name: close_account_criteria id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.close_account_criteria ALTER COLUMN id SET DEFAULT nextval('public.close_account_criteria_id_seq'::regclass);


--
-- Name: close_account_stages id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.close_account_stages ALTER COLUMN id SET DEFAULT nextval('public.close_account_stages_id_seq'::regclass);


--
-- Name: close_match_rules id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.close_match_rules ALTER COLUMN id SET DEFAULT nextval('public.close_match_rules_id_seq'::regclass);


--
-- Name: close_voucher_maps id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.close_voucher_maps ALTER COLUMN id SET DEFAULT nextval('public.close_voucher_maps_id_seq'::regclass);


--
-- Name: close_vouchers id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.close_vouchers ALTER COLUMN id SET DEFAULT nextval('public.close_vouchers_id_seq'::regclass);


--
-- Name: common_codes id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.common_codes ALTER COLUMN id SET DEFAULT nextval('public.common_codes_id_seq'::regclass);


--
-- Name: cost_adjustments id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cost_adjustments ALTER COLUMN id SET DEFAULT nextval('public.cost_adjustments_id_seq'::regclass);


--
-- Name: cost_entries id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cost_entries ALTER COLUMN id SET DEFAULT nextval('public.cost_entries_id_seq'::regclass);


--
-- Name: cost_entry_details id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cost_entry_details ALTER COLUMN id SET DEFAULT nextval('public.cost_entry_details_id_seq'::regclass);


--
-- Name: error_logs log_id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.error_logs ALTER COLUMN log_id SET DEFAULT nextval('public.error_logs_id_seq'::regclass);


--
-- Name: extra_cols id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.extra_cols ALTER COLUMN id SET DEFAULT nextval('public.extra_cols_id_seq'::regclass);


--
-- Name: fx_applied_rates id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fx_applied_rates ALTER COLUMN id SET DEFAULT nextval('public.fx_applied_rates_id_seq'::regclass);


--
-- Name: guidelines id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.guidelines ALTER COLUMN id SET DEFAULT nextval('public.guidelines_id_seq'::regclass);


--
-- Name: management_plan_account_status id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.management_plan_account_status ALTER COLUMN id SET DEFAULT nextval('public.management_plan_account_status_id_seq'::regclass);


--
-- Name: management_plan_entries id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.management_plan_entries ALTER COLUMN id SET DEFAULT nextval('public.management_plan_entries_id_seq'::regclass);


--
-- Name: management_plan_entry_details id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.management_plan_entry_details ALTER COLUMN id SET DEFAULT nextval('public.management_plan_entry_details_id_seq'::regclass);


--
-- Name: mst_asset_classes id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.mst_asset_classes ALTER COLUMN id SET DEFAULT nextval('public.mst_asset_classes_id_seq'::regclass);


--
-- Name: mst_change_logs id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.mst_change_logs ALTER COLUMN id SET DEFAULT nextval('public.mst_change_logs_id_seq'::regclass);


--
-- Name: mst_change_rows id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.mst_change_rows ALTER COLUMN id SET DEFAULT nextval('public.mst_change_rows_id_seq'::regclass);


--
-- Name: mst_cost_element_snapshots id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.mst_cost_element_snapshots ALTER COLUMN id SET DEFAULT nextval('public.mst_cost_element_snapshots_id_seq'::regclass);


--
-- Name: mst_cost_elements id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.mst_cost_elements ALTER COLUMN id SET DEFAULT nextval('public.mst_cost_elements_id_seq'::regclass);


--
-- Name: mst_dept_codes id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.mst_dept_codes ALTER COLUMN id SET DEFAULT nextval('public.mst_dept_codes_id_seq'::regclass);


--
-- Name: mst_fx_rates id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.mst_fx_rates ALTER COLUMN id SET DEFAULT nextval('public.mst_fx_rates_id_seq'::regclass);


--
-- Name: mst_plm_tasks id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.mst_plm_tasks ALTER COLUMN id SET DEFAULT nextval('public.mst_plm_tasks_id_seq'::regclass);


--
-- Name: mst_products id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.mst_products ALTER COLUMN id SET DEFAULT nextval('public.mst_products_id_seq'::regclass);


--
-- Name: overseas_actual_first_rows id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_actual_first_rows ALTER COLUMN id SET DEFAULT nextval('public.overseas_actual_first_rows_id_seq'::regclass);


--
-- Name: overseas_cost_headers id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_cost_headers ALTER COLUMN id SET DEFAULT nextval('public.overseas_cost_headers_id_seq'::regclass);


--
-- Name: overseas_cp_rates id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_cp_rates ALTER COLUMN id SET DEFAULT nextval('public.overseas_cp_rates_id_seq'::regclass);


--
-- Name: overseas_cp_rows id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_cp_rows ALTER COLUMN id SET DEFAULT nextval('public.overseas_cp_rows_id_seq'::regclass);


--
-- Name: overseas_fx_rule_overrides id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_fx_rule_overrides ALTER COLUMN id SET DEFAULT nextval('public.overseas_fx_rule_overrides_id_seq'::regclass);


--
-- Name: overseas_lab_hr_metrics id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_lab_hr_metrics ALTER COLUMN id SET DEFAULT nextval('public.overseas_lab_hr_metrics_id_seq'::regclass);


--
-- Name: overseas_lab_revisions id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_lab_revisions ALTER COLUMN id SET DEFAULT nextval('public.overseas_lab_revisions_id_seq'::regclass);


--
-- Name: overseas_lab_sheets id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_lab_sheets ALTER COLUMN id SET DEFAULT nextval('public.overseas_lab_sheets_id_seq'::regclass);


--
-- Name: overseas_labs id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_labs ALTER COLUMN id SET DEFAULT nextval('public.overseas_labs_id_seq'::regclass);


--
-- Name: overseas_reason_rows id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_reason_rows ALTER COLUMN id SET DEFAULT nextval('public.overseas_reason_rows_id_seq'::regclass);


--
-- Name: overseas_vendor_row_details id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_vendor_row_details ALTER COLUMN id SET DEFAULT nextval('public.overseas_vendor_row_details_id_seq'::regclass);


--
-- Name: overseas_vendor_rows id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_vendor_rows ALTER COLUMN id SET DEFAULT nextval('public.overseas_vendor_rows_id_seq'::regclass);


--
-- Name: row_aliases id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.row_aliases ALTER COLUMN id SET DEFAULT nextval('public.row_aliases_id_seq'::regclass);


--
-- Name: sheet_rows id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sheet_rows ALTER COLUMN id SET DEFAULT nextval('public.sheet_rows_id_seq'::regclass);


--
-- Name: text_translations id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.text_translations ALTER COLUMN id SET DEFAULT nextval('public.text_translations_id_seq'::regclass);


--
-- Name: variance_drivers id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.variance_drivers ALTER COLUMN id SET DEFAULT nextval('public.variance_drivers_id_seq'::regclass);


--
-- Name: variance_reasons id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.variance_reasons ALTER COLUMN id SET DEFAULT nextval('public.variance_reasons_id_seq'::regclass);


--
-- Name: version_account_status id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.version_account_status ALTER COLUMN id SET DEFAULT nextval('public.version_account_status_id_seq'::regclass);


--
-- Name: versions id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.versions ALTER COLUMN id SET DEFAULT nextval('public.versions_id_seq'::regclass);


--
-- Name: account_progress account_progress_account_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.account_progress
    ADD CONSTRAINT account_progress_account_id_key UNIQUE (account_id);


--
-- Name: account_progress account_progress_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.account_progress
    ADD CONSTRAINT account_progress_pkey PRIMARY KEY (id);


--
-- Name: account_steps account_steps_account_id_step_order_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.account_steps
    ADD CONSTRAINT account_steps_account_id_step_order_key UNIQUE (account_id, step_order);


--
-- Name: account_steps account_steps_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.account_steps
    ADD CONSTRAINT account_steps_pkey PRIMARY KEY (id);


--
-- Name: accounts accounts_key_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.accounts
    ADD CONSTRAINT accounts_key_key UNIQUE (key);


--
-- Name: accounts accounts_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.accounts
    ADD CONSTRAINT accounts_pkey PRIMARY KEY (id);


--
-- Name: anomaly_rule_logs anomaly_rule_logs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.anomaly_rule_logs
    ADD CONSTRAINT anomaly_rule_logs_pkey PRIMARY KEY (id);


--
-- Name: anomaly_rules anomaly_rules_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.anomaly_rules
    ADD CONSTRAINT anomaly_rules_pkey PRIMARY KEY (id);


--
-- Name: carry_defs carry_defs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.carry_defs
    ADD CONSTRAINT carry_defs_pkey PRIMARY KEY (id);


--
-- Name: close_account_criteria close_account_criteria_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.close_account_criteria
    ADD CONSTRAINT close_account_criteria_pkey PRIMARY KEY (id);


--
-- Name: close_account_stages close_account_stages_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.close_account_stages
    ADD CONSTRAINT close_account_stages_pkey PRIMARY KEY (id);


--
-- Name: close_match_rules close_match_rules_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.close_match_rules
    ADD CONSTRAINT close_match_rules_pkey PRIMARY KEY (id);


--
-- Name: close_voucher_maps close_voucher_maps_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.close_voucher_maps
    ADD CONSTRAINT close_voucher_maps_pkey PRIMARY KEY (id);


--
-- Name: close_vouchers close_vouchers_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.close_vouchers
    ADD CONSTRAINT close_vouchers_pkey PRIMARY KEY (id);


--
-- Name: common_code_groups common_code_groups_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.common_code_groups
    ADD CONSTRAINT common_code_groups_pkey PRIMARY KEY (group_code);


--
-- Name: common_codes common_codes_group_code_code_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.common_codes
    ADD CONSTRAINT common_codes_group_code_code_key UNIQUE (group_code, code);


--
-- Name: common_codes common_codes_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.common_codes
    ADD CONSTRAINT common_codes_pkey PRIMARY KEY (id);


--
-- Name: cost_adjustments cost_adjustments_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cost_adjustments
    ADD CONSTRAINT cost_adjustments_pkey PRIMARY KEY (id);


--
-- Name: cost_entries cost_entries_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cost_entries
    ADD CONSTRAINT cost_entries_pkey PRIMARY KEY (id);


--
-- Name: cost_entry_details cost_entry_details_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cost_entry_details
    ADD CONSTRAINT cost_entry_details_pkey PRIMARY KEY (id);


--
-- Name: cost_scenarios cost_scenarios_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cost_scenarios
    ADD CONSTRAINT cost_scenarios_pkey PRIMARY KEY (account_key, yyyymm, version_type, scenario_code);


--
-- Name: error_logs error_logs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.error_logs
    ADD CONSTRAINT error_logs_pkey PRIMARY KEY (log_id);


--
-- Name: extra_cols extra_cols_account_key_scope_key_version_type_yyyymm_label_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.extra_cols
    ADD CONSTRAINT extra_cols_account_key_scope_key_version_type_yyyymm_label_key UNIQUE (account_key, scope_key, version_type, yyyymm, label);


--
-- Name: extra_cols extra_cols_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.extra_cols
    ADD CONSTRAINT extra_cols_pkey PRIMARY KEY (id);


--
-- Name: fx_applied_rates fx_applied_rates_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fx_applied_rates
    ADD CONSTRAINT fx_applied_rates_pkey PRIMARY KEY (id);


--
-- Name: guidelines guidelines_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.guidelines
    ADD CONSTRAINT guidelines_pkey PRIMARY KEY (id);


--
-- Name: management_plan_account_status management_plan_account_status_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.management_plan_account_status
    ADD CONSTRAINT management_plan_account_status_pkey PRIMARY KEY (id);


--
-- Name: management_plan_entries management_plan_entries_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.management_plan_entries
    ADD CONSTRAINT management_plan_entries_pkey PRIMARY KEY (id);


--
-- Name: management_plan_entry_details management_plan_entry_details_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.management_plan_entry_details
    ADD CONSTRAINT management_plan_entry_details_pkey PRIMARY KEY (id);


--
-- Name: management_plan_versions management_plan_versions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.management_plan_versions
    ADD CONSTRAINT management_plan_versions_pkey PRIMARY KEY (year, version_code);


--
-- Name: mst_asset_classes mst_asset_classes_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.mst_asset_classes
    ADD CONSTRAINT mst_asset_classes_pkey PRIMARY KEY (id);


--
-- Name: mst_change_logs mst_change_logs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.mst_change_logs
    ADD CONSTRAINT mst_change_logs_pkey PRIMARY KEY (id);


--
-- Name: mst_change_rows mst_change_rows_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.mst_change_rows
    ADD CONSTRAINT mst_change_rows_pkey PRIMARY KEY (id);


--
-- Name: mst_cost_element_snapshots mst_cost_element_snapshots_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.mst_cost_element_snapshots
    ADD CONSTRAINT mst_cost_element_snapshots_pkey PRIMARY KEY (id);


--
-- Name: mst_cost_elements mst_cost_elements_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.mst_cost_elements
    ADD CONSTRAINT mst_cost_elements_pkey PRIMARY KEY (id);


--
-- Name: mst_dept_codes mst_dept_codes_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.mst_dept_codes
    ADD CONSTRAINT mst_dept_codes_pkey PRIMARY KEY (id);


--
-- Name: mst_fx_rates mst_fx_rates_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.mst_fx_rates
    ADD CONSTRAINT mst_fx_rates_pkey PRIMARY KEY (id);


--
-- Name: mst_plm_tasks mst_plm_tasks_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.mst_plm_tasks
    ADD CONSTRAINT mst_plm_tasks_pkey PRIMARY KEY (id);


--
-- Name: mst_products mst_products_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.mst_products
    ADD CONSTRAINT mst_products_pkey PRIMARY KEY (id);


--
-- Name: overseas_actual_first_rows overseas_actual_first_rows_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_actual_first_rows
    ADD CONSTRAINT overseas_actual_first_rows_pkey PRIMARY KEY (id);


--
-- Name: overseas_cost_headers overseas_cost_headers_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_cost_headers
    ADD CONSTRAINT overseas_cost_headers_pkey PRIMARY KEY (id);


--
-- Name: overseas_cp_rates overseas_cp_rates_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_cp_rates
    ADD CONSTRAINT overseas_cp_rates_pkey PRIMARY KEY (id);


--
-- Name: overseas_cp_rows overseas_cp_rows_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_cp_rows
    ADD CONSTRAINT overseas_cp_rows_pkey PRIMARY KEY (id);


--
-- Name: overseas_fx_rule_overrides overseas_fx_rule_overrides_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_fx_rule_overrides
    ADD CONSTRAINT overseas_fx_rule_overrides_pkey PRIMARY KEY (id);


--
-- Name: overseas_lab_hr_metrics overseas_lab_hr_metrics_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_lab_hr_metrics
    ADD CONSTRAINT overseas_lab_hr_metrics_pkey PRIMARY KEY (id);


--
-- Name: overseas_lab_revisions overseas_lab_revisions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_lab_revisions
    ADD CONSTRAINT overseas_lab_revisions_pkey PRIMARY KEY (id);


--
-- Name: overseas_lab_sheets overseas_lab_sheets_lab_code_sheet_key_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_lab_sheets
    ADD CONSTRAINT overseas_lab_sheets_lab_code_sheet_key_key UNIQUE (lab_code, sheet_key);


--
-- Name: overseas_lab_sheets overseas_lab_sheets_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_lab_sheets
    ADD CONSTRAINT overseas_lab_sheets_pkey PRIMARY KEY (id);


--
-- Name: overseas_labs overseas_labs_pk_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_labs
    ADD CONSTRAINT overseas_labs_pk_key UNIQUE (pk);


--
-- Name: overseas_labs overseas_labs_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_labs
    ADD CONSTRAINT overseas_labs_pkey PRIMARY KEY (id);


--
-- Name: overseas_reason_rows overseas_reason_rows_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_reason_rows
    ADD CONSTRAINT overseas_reason_rows_pkey PRIMARY KEY (id);


--
-- Name: overseas_vendor_row_details overseas_vendor_row_details_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_vendor_row_details
    ADD CONSTRAINT overseas_vendor_row_details_pkey PRIMARY KEY (id);


--
-- Name: overseas_vendor_rows overseas_vendor_rows_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_vendor_rows
    ADD CONSTRAINT overseas_vendor_rows_pkey PRIMARY KEY (id);


--
-- Name: row_aliases row_aliases_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.row_aliases
    ADD CONSTRAINT row_aliases_pkey PRIMARY KEY (id);


--
-- Name: sheet_rows sheet_rows_account_key_scope_key_version_sheet_key_row_key_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sheet_rows
    ADD CONSTRAINT sheet_rows_account_key_scope_key_version_sheet_key_row_key_key UNIQUE (account_key, scope_key, version, sheet_key, row_key);


--
-- Name: sheet_rows sheet_rows_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sheet_rows
    ADD CONSTRAINT sheet_rows_pkey PRIMARY KEY (id);


--
-- Name: text_translations text_translations_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.text_translations
    ADD CONSTRAINT text_translations_pkey PRIMARY KEY (id);


--
-- Name: anomaly_rules uq_anomaly_rules_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.anomaly_rules
    ADD CONSTRAINT uq_anomaly_rules_key UNIQUE (account_key, rule_key);


--
-- Name: carry_defs uq_carry_defs_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.carry_defs
    ADD CONSTRAINT uq_carry_defs_key UNIQUE (account_key, kind, def_key);


--
-- Name: close_account_criteria uq_close_account_criteria_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.close_account_criteria
    ADD CONSTRAINT uq_close_account_criteria_key UNIQUE (account_key, group_no, seq);


--
-- Name: close_account_stages uq_close_account_stages_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.close_account_stages
    ADD CONSTRAINT uq_close_account_stages_key UNIQUE (yyyymm, account_key);


--
-- Name: close_match_rules uq_close_match_rules_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.close_match_rules
    ADD CONSTRAINT uq_close_match_rules_key UNIQUE (account_key, match_field, match_value);


--
-- Name: close_voucher_maps uq_close_voucher_maps_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.close_voucher_maps
    ADD CONSTRAINT uq_close_voucher_maps_key UNIQUE (yyyymm, voucher_no, line_no);


--
-- Name: close_vouchers uq_close_vouchers_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.close_vouchers
    ADD CONSTRAINT uq_close_vouchers_key UNIQUE (yyyymm, voucher_no, line_no);


--
-- Name: cost_adjustments uq_cost_adjustments_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cost_adjustments
    ADD CONSTRAINT uq_cost_adjustments_key UNIQUE (account_key, scope_code, category_code, yyyymm, version_type, scenario_code, year, month);


--
-- Name: cost_entries uq_cost_entries_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cost_entries
    ADD CONSTRAINT uq_cost_entries_key UNIQUE (account_key, scope_code, category_code, yyyymm, version_type, scenario_code);


--
-- Name: cost_entry_details uq_cost_entry_details_cost_entry_year_period_col; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cost_entry_details
    ADD CONSTRAINT uq_cost_entry_details_cost_entry_year_period_col UNIQUE (cost_entry_id, year, period_type, period, col_name);


--
-- Name: fx_applied_rates uq_fx_applied_rates_yyyymm_version_type_rule_month_currency; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.fx_applied_rates
    ADD CONSTRAINT uq_fx_applied_rates_yyyymm_version_type_rule_month_currency UNIQUE (yyyymm, version_type, rule, target_month, currency_code);


--
-- Name: guidelines uq_guidelines_topic; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.guidelines
    ADD CONSTRAINT uq_guidelines_topic UNIQUE (account_key, applies_to, topic);


--
-- Name: management_plan_account_status uq_management_plan_account_status_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.management_plan_account_status
    ADD CONSTRAINT uq_management_plan_account_status_key UNIQUE (year, version_code, account_key);


--
-- Name: management_plan_entries uq_management_plan_entries_account_scope_category_year_version; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.management_plan_entries
    ADD CONSTRAINT uq_management_plan_entries_account_scope_category_year_version UNIQUE (account_key, scope_code, category_code, year, version_code);


--
-- Name: management_plan_entry_details uq_management_plan_entry_details_entry_year_period_col; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.management_plan_entry_details
    ADD CONSTRAINT uq_management_plan_entry_details_entry_year_period_col UNIQUE (plan_entry_id, year, period_type, period, col_name);


--
-- Name: mst_asset_classes uq_mst_asset_classes_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.mst_asset_classes
    ADD CONSTRAINT uq_mst_asset_classes_key UNIQUE (asset_class);


--
-- Name: mst_cost_element_snapshots uq_mst_cost_element_snapshots_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.mst_cost_element_snapshots
    ADD CONSTRAINT uq_mst_cost_element_snapshots_key UNIQUE (basis_year, version_type, version_seq, sort_order);


--
-- Name: mst_cost_elements uq_mst_cost_elements_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.mst_cost_elements
    ADD CONSTRAINT uq_mst_cost_elements_key UNIQUE (year, sort_order);


--
-- Name: mst_dept_codes uq_mst_dept_codes_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.mst_dept_codes
    ADD CONSTRAINT uq_mst_dept_codes_key UNIQUE (basis_year, version_type, version_seq, code);


--
-- Name: mst_fx_rates uq_mst_fx_rates_yyyymm_currency_kind; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.mst_fx_rates
    ADD CONSTRAINT uq_mst_fx_rates_yyyymm_currency_kind UNIQUE (yyyymm, currency_code, kind);


--
-- Name: mst_plm_tasks uq_mst_plm_tasks_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.mst_plm_tasks
    ADD CONSTRAINT uq_mst_plm_tasks_key UNIQUE (basis_year, version_type, version_seq, task_code);


--
-- Name: mst_products uq_mst_products_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.mst_products
    ADD CONSTRAINT uq_mst_products_key UNIQUE (basis_year, version_type, version_seq, device);


--
-- Name: overseas_actual_first_rows uq_overseas_actual_first_rows_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_actual_first_rows
    ADD CONSTRAINT uq_overseas_actual_first_rows_key UNIQUE (yyyymm, lab_code);


--
-- Name: overseas_cost_headers uq_overseas_cost_headers_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_cost_headers
    ADD CONSTRAINT uq_overseas_cost_headers_key UNIQUE (lab_pk, version_type, yyyymm, col_key);


--
-- Name: overseas_cp_rates uq_overseas_cp_rates_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_cp_rates
    ADD CONSTRAINT uq_overseas_cp_rates_key UNIQUE (year, yyyymm, cl);


--
-- Name: overseas_cp_rows uq_overseas_cp_rows_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_cp_rows
    ADD CONSTRAINT uq_overseas_cp_rows_key UNIQUE (year, yyyymm, poc_type, poc_proj, title);


--
-- Name: overseas_fx_rule_overrides uq_overseas_fx_rule_overrides_yyyymm; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_fx_rule_overrides
    ADD CONSTRAINT uq_overseas_fx_rule_overrides_yyyymm UNIQUE (yyyymm);


--
-- Name: overseas_lab_hr_metrics uq_overseas_lab_hr_metrics_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_lab_hr_metrics
    ADD CONSTRAINT uq_overseas_lab_hr_metrics_key UNIQUE (category, year, version_code, lab_name);


--
-- Name: overseas_lab_revisions uq_overseas_lab_revisions_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_lab_revisions
    ADD CONSTRAINT uq_overseas_lab_revisions_key UNIQUE (lab_code, yyyymm);


--
-- Name: overseas_reason_rows uq_overseas_reason_rows_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_reason_rows
    ADD CONSTRAINT uq_overseas_reason_rows_key UNIQUE (lab_code, yyyymm, category_key, block, scenario_code);


--
-- Name: overseas_vendor_row_details uq_overseas_vendor_row_details_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_vendor_row_details
    ADD CONSTRAINT uq_overseas_vendor_row_details_key UNIQUE (vendor_row_id, year, month);


--
-- Name: overseas_vendor_rows uq_overseas_vendor_rows_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_vendor_rows
    ADD CONSTRAINT uq_overseas_vendor_rows_key UNIQUE (lab_code, yyyymm, row_no, scenario_code);


--
-- Name: row_aliases uq_row_aliases_norm; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.row_aliases
    ADD CONSTRAINT uq_row_aliases_norm UNIQUE (account_key, alias_norm);


--
-- Name: text_translations uq_text_translations_hash; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.text_translations
    ADD CONSTRAINT uq_text_translations_hash UNIQUE (source_hash);


--
-- Name: variance_drivers uq_variance_drivers_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.variance_drivers
    ADD CONSTRAINT uq_variance_drivers_key UNIQUE (account_key, yyyymm, version_type, lab_scope, driver_key);


--
-- Name: variance_reasons uq_variance_reasons_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.variance_reasons
    ADD CONSTRAINT uq_variance_reasons_key UNIQUE (account_key, yyyymm, version_type, stage, base_version, period, lab_scope, category_key);


--
-- Name: version_account_status uq_version_account_status_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.version_account_status
    ADD CONSTRAINT uq_version_account_status_key UNIQUE (version_id, account_key);


--
-- Name: versions uq_versions_yyyymm_version_type; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.versions
    ADD CONSTRAINT uq_versions_yyyymm_version_type UNIQUE (yyyymm, version_type);


--
-- Name: variance_drivers variance_drivers_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.variance_drivers
    ADD CONSTRAINT variance_drivers_pkey PRIMARY KEY (id);


--
-- Name: variance_reasons variance_reasons_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.variance_reasons
    ADD CONSTRAINT variance_reasons_pkey PRIMARY KEY (id);


--
-- Name: version_account_status version_account_status_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.version_account_status
    ADD CONSTRAINT version_account_status_pkey PRIMARY KEY (id);


--
-- Name: versions versions_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.versions
    ADD CONSTRAINT versions_pkey PRIMARY KEY (id);


--
-- Name: ix_anomaly_rule_logs_account_key; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_anomaly_rule_logs_account_key ON public.anomaly_rule_logs USING btree (account_key);


--
-- Name: ix_anomaly_rules_account_key; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_anomaly_rules_account_key ON public.anomaly_rules USING btree (account_key);


--
-- Name: ix_carry_defs_account_key; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_carry_defs_account_key ON public.carry_defs USING btree (account_key);


--
-- Name: ix_close_account_criteria_account; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_close_account_criteria_account ON public.close_account_criteria USING btree (account_key, group_no, seq);


--
-- Name: ix_close_vouchers_account_key; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_close_vouchers_account_key ON public.close_vouchers USING btree (account_key);


--
-- Name: ix_close_vouchers_period_account; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_close_vouchers_period_account ON public.close_vouchers USING btree (yyyymm, account_key);


--
-- Name: ix_cost_adjustments_lookup; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_cost_adjustments_lookup ON public.cost_adjustments USING btree (account_key, yyyymm, version_type, scenario_code);


--
-- Name: ix_cost_entries_account_version_type_yyyymm; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_cost_entries_account_version_type_yyyymm ON public.cost_entries USING btree (account_key, version_type, yyyymm);


--
-- Name: ix_cost_entries_custom_rows; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_cost_entries_custom_rows ON public.cost_entries USING btree (account_key, scope_code, category_code) WHERE (label IS NOT NULL);


--
-- Name: ix_guidelines_account_key; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_guidelines_account_key ON public.guidelines USING btree (account_key);


--
-- Name: ix_mst_change_logs_table_scope; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_mst_change_logs_table_scope ON public.mst_change_logs USING btree (table_key, scope, changed_at);


--
-- Name: ix_mst_change_rows_log; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_mst_change_rows_log ON public.mst_change_rows USING btree (log_id);


--
-- Name: ix_mst_cost_elements_account_key; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_mst_cost_elements_account_key ON public.mst_cost_elements USING btree (account_key);


--
-- Name: ix_mst_cost_elements_year_code; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_mst_cost_elements_year_code ON public.mst_cost_elements USING btree (year, code);


--
-- Name: ix_mst_plm_tasks_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_mst_plm_tasks_status ON public.mst_plm_tasks USING btree (basis_year, version_type, version_seq, status);


--
-- Name: ix_row_aliases_account_key; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_row_aliases_account_key ON public.row_aliases USING btree (account_key);


--
-- Name: ix_variance_drivers_account_key; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_variance_drivers_account_key ON public.variance_drivers USING btree (account_key);


--
-- Name: ix_variance_reasons_account_key; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_variance_reasons_account_key ON public.variance_reasons USING btree (account_key);


--
-- Name: uq_cost_scenarios_final; Type: INDEX; Schema: public; Owner: -
--

CREATE UNIQUE INDEX uq_cost_scenarios_final ON public.cost_scenarios USING btree (account_key, yyyymm, version_type) WHERE is_final;


--
-- Name: cost_entries trg_cost_entries_origin_scenario; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_cost_entries_origin_scenario BEFORE INSERT ON public.cost_entries FOR EACH ROW EXECUTE FUNCTION public.ensure_origin_scenario();


--
-- Name: overseas_reason_rows trg_overseas_reason_rows_origin_scenario; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_overseas_reason_rows_origin_scenario BEFORE INSERT ON public.overseas_reason_rows FOR EACH ROW EXECUTE FUNCTION public.ensure_origin_scenario();


--
-- Name: overseas_vendor_rows trg_overseas_vendor_rows_origin_scenario; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trg_overseas_vendor_rows_origin_scenario BEFORE INSERT ON public.overseas_vendor_rows FOR EACH ROW EXECUTE FUNCTION public.ensure_origin_scenario();


--
-- Name: account_progress account_progress_account_id_current_step_order_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.account_progress
    ADD CONSTRAINT account_progress_account_id_current_step_order_fkey FOREIGN KEY (account_id, current_step_order) REFERENCES public.account_steps(account_id, step_order);


--
-- Name: account_progress account_progress_account_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.account_progress
    ADD CONSTRAINT account_progress_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id);


--
-- Name: account_steps account_steps_account_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.account_steps
    ADD CONSTRAINT account_steps_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.accounts(id);


--
-- Name: cost_adjustments cost_adjustments_account_key_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cost_adjustments
    ADD CONSTRAINT cost_adjustments_account_key_fkey FOREIGN KEY (account_key) REFERENCES public.accounts(key);


--
-- Name: cost_scenarios cost_scenarios_account_key_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cost_scenarios
    ADD CONSTRAINT cost_scenarios_account_key_fkey FOREIGN KEY (account_key) REFERENCES public.accounts(key);


--
-- Name: extra_cols extra_cols_account_key_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.extra_cols
    ADD CONSTRAINT extra_cols_account_key_fkey FOREIGN KEY (account_key) REFERENCES public.accounts(key);


--
-- Name: anomaly_rule_logs fk_anomaly_rule_logs_account_key; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.anomaly_rule_logs
    ADD CONSTRAINT fk_anomaly_rule_logs_account_key FOREIGN KEY (account_key) REFERENCES public.accounts(key);


--
-- Name: anomaly_rules fk_anomaly_rules_account_key; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.anomaly_rules
    ADD CONSTRAINT fk_anomaly_rules_account_key FOREIGN KEY (account_key) REFERENCES public.accounts(key);


--
-- Name: carry_defs fk_carry_defs_account_key; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.carry_defs
    ADD CONSTRAINT fk_carry_defs_account_key FOREIGN KEY (account_key) REFERENCES public.accounts(key);


--
-- Name: close_account_criteria fk_close_account_criteria_account_key_accounts; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.close_account_criteria
    ADD CONSTRAINT fk_close_account_criteria_account_key_accounts FOREIGN KEY (account_key) REFERENCES public.accounts(key);


--
-- Name: common_codes fk_common_codes_group_code_common_code_groups; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.common_codes
    ADD CONSTRAINT fk_common_codes_group_code_common_code_groups FOREIGN KEY (group_code) REFERENCES public.common_code_groups(group_code);


--
-- Name: cost_adjustments fk_cost_adjustments_scenario; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cost_adjustments
    ADD CONSTRAINT fk_cost_adjustments_scenario FOREIGN KEY (account_key, yyyymm, version_type, scenario_code) REFERENCES public.cost_scenarios(account_key, yyyymm, version_type, scenario_code) ON DELETE CASCADE;


--
-- Name: cost_entries fk_cost_entries_account_key_accounts; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cost_entries
    ADD CONSTRAINT fk_cost_entries_account_key_accounts FOREIGN KEY (account_key) REFERENCES public.accounts(key);


--
-- Name: cost_entries fk_cost_entries_scenario; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cost_entries
    ADD CONSTRAINT fk_cost_entries_scenario FOREIGN KEY (account_key, yyyymm, version_type, scenario_code) REFERENCES public.cost_scenarios(account_key, yyyymm, version_type, scenario_code) ON DELETE CASCADE;


--
-- Name: cost_entry_details fk_cost_entry_details_cost_entry_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cost_entry_details
    ADD CONSTRAINT fk_cost_entry_details_cost_entry_id FOREIGN KEY (cost_entry_id) REFERENCES public.cost_entries(id) ON DELETE CASCADE;


--
-- Name: management_plan_account_status fk_management_plan_account_status_year_version_code; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.management_plan_account_status
    ADD CONSTRAINT fk_management_plan_account_status_year_version_code FOREIGN KEY (year, version_code) REFERENCES public.management_plan_versions(year, version_code) ON DELETE CASCADE;


--
-- Name: management_plan_entries fk_management_plan_entries_account_key_accounts; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.management_plan_entries
    ADD CONSTRAINT fk_management_plan_entries_account_key_accounts FOREIGN KEY (account_key) REFERENCES public.accounts(key);


--
-- Name: management_plan_entries fk_management_plan_entries_year_version_code; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.management_plan_entries
    ADD CONSTRAINT fk_management_plan_entries_year_version_code FOREIGN KEY (year, version_code) REFERENCES public.management_plan_versions(year, version_code);


--
-- Name: management_plan_entry_details fk_management_plan_entry_details_plan_entry_id; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.management_plan_entry_details
    ADD CONSTRAINT fk_management_plan_entry_details_plan_entry_id FOREIGN KEY (plan_entry_id) REFERENCES public.management_plan_entries(id) ON DELETE CASCADE;


--
-- Name: overseas_reason_rows fk_overseas_reason_rows_scenario; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_reason_rows
    ADD CONSTRAINT fk_overseas_reason_rows_scenario FOREIGN KEY (account_key, yyyymm, version_type, scenario_code) REFERENCES public.cost_scenarios(account_key, yyyymm, version_type, scenario_code) ON DELETE CASCADE;


--
-- Name: overseas_vendor_rows fk_overseas_vendor_rows_scenario; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_vendor_rows
    ADD CONSTRAINT fk_overseas_vendor_rows_scenario FOREIGN KEY (account_key, yyyymm, version_type, scenario_code) REFERENCES public.cost_scenarios(account_key, yyyymm, version_type, scenario_code) ON DELETE CASCADE;


--
-- Name: row_aliases fk_row_aliases_account_key; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.row_aliases
    ADD CONSTRAINT fk_row_aliases_account_key FOREIGN KEY (account_key) REFERENCES public.accounts(key);


--
-- Name: sheet_rows fk_sheet_rows_account_key_accounts; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.sheet_rows
    ADD CONSTRAINT fk_sheet_rows_account_key_accounts FOREIGN KEY (account_key) REFERENCES public.accounts(key);


--
-- Name: variance_drivers fk_variance_drivers_account_key; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.variance_drivers
    ADD CONSTRAINT fk_variance_drivers_account_key FOREIGN KEY (account_key) REFERENCES public.accounts(key);


--
-- Name: variance_reasons fk_variance_reasons_account_key; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.variance_reasons
    ADD CONSTRAINT fk_variance_reasons_account_key FOREIGN KEY (account_key) REFERENCES public.accounts(key);


--
-- Name: mst_change_rows mst_change_rows_log_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.mst_change_rows
    ADD CONSTRAINT mst_change_rows_log_id_fkey FOREIGN KEY (log_id) REFERENCES public.mst_change_logs(id) ON DELETE CASCADE;


--
-- Name: overseas_vendor_row_details overseas_vendor_row_details_vendor_row_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.overseas_vendor_row_details
    ADD CONSTRAINT overseas_vendor_row_details_vendor_row_id_fkey FOREIGN KEY (vendor_row_id) REFERENCES public.overseas_vendor_rows(id) ON DELETE CASCADE;


--
-- Name: version_account_status version_account_status_version_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.version_account_status
    ADD CONSTRAINT version_account_status_version_id_fkey FOREIGN KEY (version_id) REFERENCES public.versions(id) ON DELETE CASCADE;


--
-- PostgreSQL database dump complete
--


