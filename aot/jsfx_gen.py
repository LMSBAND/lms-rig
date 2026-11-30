#!/usr/bin/env python3
"""Translate the bytecode of a JSFX (the output of jsfx_dump) to C++.

    jsfx_gen.py in.ir out.cpp

Each instruction becomes the statement the EEL2 interpreter runs for it
(GLUE_CALL_CODE in WDL/eel2/glue_port.h). The interpreter's two stacks have a
depth that is known at every instruction, so their items become local
variables, and the C++ compiler does the rest.
"""
import re
import sys

MATH = {
    'sin': 'std::sin({})', 'cos': 'std::cos({})', 'tan': 'std::tan({})',
    'asin': 'std::asin({})', 'acos': 'std::acos({})', 'atan': 'std::atan({})',
    'exp': 'std::exp({})', 'log': 'std::log({})', 'log10': 'std::log10({})',
    'floor': 'std::floor({})', 'ceil': 'std::ceil({})',
    'sqrt': 'std::sqrt(std::fabs({}))', 'rand': 'nseel_int_rand({})',
}
MATH2 = {'pow': 'std::pow({}, {})', 'atan2': 'std::atan2({}, {})'}

LOOP_MAX = 'NSEEL_LOOPFUNC_SUPPORT_MAXLEN'
CLOSE = 'NSEEL_CLOSEFACTOR'


class Bad(Exception):
    pass


class Block:
    def __init__(self, sec, index):
        self.sec = sec
        self.index = index
        self.ins = []          # (offset, op, [operands])
        self.fp_out = None     # items left on the FP stack at its RET
        self.lines = None
        self.fp_max = 0
        self.stk_max = 0


class Section:
    def __init__(self, kind, index, empty):
        self.kind = kind
        self.index = index
        self.empty = empty
        self.blocks = []

    @property
    def tag(self):
        return '%s%d' % (self.kind, self.index)


def parse(path):
    mod = {'vars': [], 'sections': []}
    sec = blk = None
    for line in open(path):
        t = line.split()
        if not t:
            continue
        if t[0] == 'M':
            mod['name'], mod['hash'] = t[1], t[2]
            mod['nvars'], mod['ncells'], mod['nraw'], mod['ninit'] = map(int, t[3:7])
        elif t[0] == 'V':
            mod['vars'].append(t[2])
        elif t[0] == 'S':
            sec = Section(t[1], int(t[2]), len(t) > 3)
            mod['sections'].append(sec)
        elif t[0] == 'B':
            blk = Block(sec, int(t[1]))
            sec.blocks.append(blk)
        else:
            # "V:name", "K:n" and "F:name" only say what an operand is
            blk.ins.append((int(t[0]), t[1], [x for x in t[2:] if x[1] != ':' or x[0] == 'M']))
    return mod


class Gen:
    def __init__(self, mod):
        self.mod = mod
        self.consts = {}  # bits -> index, of the constants that are taken by address

    def literal(self, bits):
        import struct
        v = struct.unpack('<d', struct.pack('<Q', bits))[0]
        if v != v or v in (float('inf'), float('-inf')):
            return 'from_bits(UINT64_C(0x%016x))' % bits
        if v == int(v) and abs(v) < 1e15:
            return '%d.0' % int(v) if (v != 0 or bits == 0) else '-0.0'
        return v.hex()

    def value(self, o):
        if o[0] == 'V':
            return '(*V[%s])' % o[1:]
        if o[0] == 'C':
            return 'C[%s]' % o[1:]
        if o[0] == 'K':
            return self.literal(int(o[1:], 16))
        raise Bad('value of ' + o)

    def addr(self, o):
        if o[0] == 'V':
            return 'V[%s]' % o[1:]
        if o[0] == 'C':
            return '&C[%s]' % o[1:]
        if o[0] == 'K':
            n = self.consts.setdefault(int(o[1:], 16), len(self.consts))
            return '(double *)&K[%d]' % n
        if o[0] == 'I':
            return '(double *)(intptr_t)%s' % o[1:]
        raise Bad('address of ' + o)

    def block(self, b):
        """Translate one block; the blocks it calls come first."""
        if b.lines is not None:
            return
        if b.fp_out == 'busy':
            raise Bad('recursion')
        b.fp_out = 'busy'

        sec = b.sec
        targets = set()
        for off, op, a in b.ins:
            for x in a:
                if x[0] == 'J':
                    targets.add(int(x[1:]))

        out = []
        at = {}        # offset -> (fp depth, stack depth) expected there by a jump
        state = (0, 0)
        fp_max = stk_max = 0

        def f(k):      # the k-th item from the top of the FP stack, 1 the top
            if state[0] - k < 0:
                raise Bad('%s B%d @%d: FP stack underflow' % (sec.tag, b.index, off))
            return 'f%d' % (state[0] - k)

        def sl(k=0):   # the stack item k items under the stack pointer
            if state[1] - k <= 0:
                raise Bad('%s B%d @%d: stack underflow' % (sec.tag, b.index, off))
            return 'stk[N - %d]' % (state[1] - k)

        def jump(target, st):
            if at.setdefault(target, st) != st:
                raise Bad('%s B%d @%d: stacks differ at %d' % (sec.tag, b.index, off, target))
            return 'goto L%d;' % target

        fp_out = None
        for off, op, a in b.ins:
            if off in targets:
                if state is None:
                    if off not in at:
                        raise Bad('%s B%d @%d: unreachable' % (sec.tag, b.index, off))
                    state = at[off]
                elif at.setdefault(off, state) != state:
                    raise Bad('%s B%d @%d: stacks differ' % (sec.tag, b.index, off))
                out.append('L%d:;' % off)
            elif state is None:
                raise Bad('%s B%d @%d: unreachable' % (sec.tag, b.index, off))
            d, e = state
            nd, ne = d, e
            falls = True
            w = None

            if op == 'NOP':
                w = ''
            elif op == 'RET':
                if e != 0 or d not in (0, 1):
                    raise Bad('%s B%d @%d: returns with stacks %d %d' % (sec.tag, b.index, off, d, e))
                if fp_out not in (None, d):
                    raise Bad('%s B%d: returns differ' % (sec.tag, b.index))
                fp_out = d
                if b.index == 0:
                    w = 'return;'
                else:
                    w = 'return ret{p1, %s};' % ('f0' if d else '0.0')
                falls = False
            elif op == 'JMP_NC':
                w = jump(int(a[0][1:]), state)
                falls = False
            elif op == 'JMP_IF_P1_Z':
                w = 'if (!p1) ' + jump(int(a[0][1:]), state)
            elif op == 'JMP_IF_P1_NZ':
                w = 'if (p1) ' + jump(int(a[0][1:]), state)
            elif op == 'MOV_FPTOP_DV':
                nd = d + 1
                w = 'f%d = %s;' % (d, self.value(a[0]))
            elif op in ('MOV_P1_DV', 'MOV_P2_DV', 'MOV_P3_DV'):
                w = 'p%s = %s;' % (op[5], self.addr(a[0]))
            elif op == '_RESET_WTP':
                w = 'wtp = (double *)X[%s];' % a[0][1:]
            elif op == 'PUSH_P1':
                ne = e + 1
                state = (d, ne)
                w = '%s.p = p1;' % sl()
            elif op == 'PUSH_P1PTR_AS_VALUE':
                ne = e + 1
                state = (d, ne)
                w = '%s.d = *p1;' % sl()
            elif op in ('POP_P1', 'POP_P2', 'POP_P3'):
                w = 'p%s = %s.p;' % (op[5], sl())
                ne = e - 1
            elif op == 'POP_VALUE_TO_ADDR':
                w = '%s = %s.d;' % (self.value(a[0]), sl())
                ne = e - 1
            elif op == 'MOVE_STACK':
                n = int(a[0][1:])
                if n % 8:
                    raise Bad('stack moved by %d' % n)
                ne = e - n // 8
                w = ''
            elif op == 'STORE_P1_TO_STACK_AT_OFFS':
                n = int(a[0][1:])
                if n % 8 or n < 0:
                    raise Bad('stack offset %d' % n)
                w = '%s.p = p1;' % sl(n // 8)
            elif op in ('MOVE_STACKPTR_TO_P1', 'MOVE_STACKPTR_TO_P2', 'MOVE_STACKPTR_TO_P3'):
                w = 'p%s = (double *)&%s;' % (op[-1], sl())
            elif op in ('SET_P2_FROM_P1', 'SET_P3_FROM_P1'):
                w = 'p%s = p1;' % op[5]
            elif op == 'COPY_VALUE_AT_P1_TO_ADDR':
                w = '%s = *p1;' % self.value(a[0])
            elif op in ('SET_P1_FROM_WTP', 'SET_P2_FROM_WTP', 'SET_P3_FROM_WTP'):
                w = 'p%s = wtp;' % op[5]
            elif op == 'POP_FPSTACK_TO_PTR':
                w = '%s = %s;' % (self.value(a[0]), f(1))
                nd = d - 1
            elif op == 'POP_FPSTACK_TOSTACK':
                ne = e + 1
                w = 'stk[N - %d].d = %s;' % (ne, f(1))
                nd = d - 1
            elif op in ('PUSH_VAL_AT_P1_TO_FPSTACK', 'PUSH_VAL_AT_P2_TO_FPSTACK', 'PUSH_VAL_AT_P3_TO_FPSTACK'):
                nd = d + 1
                w = 'f%d = *p%s;' % (d, op[13])
            elif op == 'POP_FPSTACK_TO_WTP':
                w = '*wtp++ = %s;' % f(1)
                nd = d - 1
            elif op == 'SET_P1_Z':
                w = 'p1 = nullptr;'
            elif op == 'SET_P1_NZ':
                w = 'p1 = yes;'
            elif op == 'LOOP_LOADCNT':
                # the count, then the work table to go back to on each turn
                nd, ne = d - 1, e + 2
                skip = jump(int(a[0][1:]), (nd, e))
                w = ('{ int n = (int)%s; if (n < 1) %s if (n > %s) n = %s; stk[N - %d].i = n; stk[N - %d].p = wtp; }'
                     % (f(1), skip, LOOP_MAX, LOOP_MAX, e + 1, e + 2))
            elif op == 'LOOP_END':
                w = 'wtp = %s.p; if (--%s.i > 0) %s' % (sl(), sl(1), jump(int(a[0][1:]), state))
                ne = e - 2
            elif op == 'WHILE_SETUP':
                ne = e + 1
                w = 'stk[N - %d].i = %s;' % (ne, LOOP_MAX)
            elif op == 'WHILE_BEGIN':
                ne = e + 1
                w = 'stk[N - %d].p = wtp;' % ne
            elif op == 'WHILE_END':
                ne = e - 1
                w = 'wtp = %s.p; if (--%s.i <= 0) %s' % (sl(), sl(1), jump(int(a[0][1:]), (d, e - 2)))
            elif op == 'WHILE_CHECK_RV':
                w = 'if (p1) ' + jump(int(a[0][1:]), state)
                ne = e - 1
            elif op == 'BNOT':
                w = 'p1 = p1 ? nullptr : yes;'
            elif op in ('EQUAL', 'EQUAL_EXACT', 'NOTEQUAL', 'NOTEQUAL_EXACT', 'ABOVE', 'BELOWEQ'):
                t, u = f(1), f(2)
                cond = {
                    'EQUAL': 'std::fabs(%s - %s) < %s' % (t, u, CLOSE),
                    'EQUAL_EXACT': '%s == %s' % (t, u),
                    'NOTEQUAL': 'std::fabs(%s - %s) >= %s' % (t, u, CLOSE),
                    'NOTEQUAL_EXACT': '%s != %s' % (t, u),
                    'ABOVE': '%s < %s' % (t, u),
                    'BELOWEQ': '%s >= %s' % (t, u),
                }[op]
                w = 'p1 = %s ? yes : nullptr;' % cond
                nd = d - 2
            elif op in ('ADD', 'SUB', 'MUL', 'DIV'):
                w = '%s %s= %s;' % (f(2), {'ADD': '+', 'SUB': '-', 'MUL': '*', 'DIV': '/'}[op], f(1))
                nd = d - 1
            elif op in ('AND', 'OR', 'XOR'):
                c = {'AND': '&', 'OR': '|', 'XOR': '^'}[op]
                w = '%s = (double)(((WDL_INT64)%s) %s (WDL_INT64)(%s));' % (f(2), f(1), c, f(2))
                nd = d - 1
            elif op == 'OR0':
                w = '%s = (double)((WDL_INT64)(%s));' % (f(1), f(1))
            elif op in ('ADD_OP', 'SUB_OP', 'MUL_OP', 'DIV_OP'):
                c = {'ADD_OP': '+', 'SUB_OP': '-', 'MUL_OP': '*', 'DIV_OP': '/'}[op]
                w = '*(p1 = p2) = filter(*p2 %s %s);' % (c, f(1))
                nd = d - 1
            elif op in ('ADD_OP_FAST', 'SUB_OP_FAST', 'MUL_OP_FAST', 'DIV_OP_FAST'):
                c = {'ADD': '+', 'SUB': '-', 'MUL': '*', 'DIV': '/'}[op[:3]]
                w = '*(p1 = p2) %s= %s;' % (c, f(1))
                nd = d - 1
            elif op in ('AND_OP', 'OR_OP', 'XOR_OP'):
                c = {'AND_OP': '&', 'OR_OP': '|', 'XOR_OP': '^'}[op]
                w = 'p1 = p2; *p2 = (double)(((WDL_INT64)*p2) %s (WDL_INT64)%s);' % (c, f(1))
                nd = d - 1
            elif op == 'UMINUS':
                w = '%s = -%s;' % (f(1), f(1))
            elif op == 'ASSIGN':
                w = '*p2 = filter(*p1); p1 = p2;'
            elif op == 'ASSIGN_FAST':
                w = '*p2 = *p1; p1 = p2;'
            elif op == 'ASSIGN_FAST_FROMFP':
                w = '*p2 = %s; p1 = p2;' % f(1)
                nd = d - 1
            elif op == 'ASSIGN_FROMFP':
                w = '*p2 = filter(%s); p1 = p2;' % f(1)
                nd = d - 1
            elif op == 'MOD':
                w = '%s = mod(%s, %s);' % (f(2), f(2), f(1))
                nd = d - 1
            elif op == 'MOD_OP':
                w = '*p2 = mod(*p2, %s); p1 = p2;' % f(1)
                nd = d - 1
            elif op in ('SHR', 'SHL'):
                w = '%s = (double)(((int)%s) %s (int)%s);' % (f(2), f(2), '>>' if op == 'SHR' else '<<', f(1))
                nd = d - 1
            elif op == 'SQR':
                w = '%s *= %s;' % (f(1), f(1))
            elif op == 'MIN':
                w = 'if (*p1 > *p2) p1 = p2;'
            elif op == 'MAX':
                w = 'if (*p1 < *p2) p1 = p2;'
            elif op == 'MIN_FP':
                w = 'if (%s < %s) %s = %s;' % (f(1), f(2), f(2), f(1))
                nd = d - 1
            elif op == 'MAX_FP':
                w = 'if (%s > %s) %s = %s;' % (f(1), f(2), f(2), f(1))
                nd = d - 1
            elif op == 'ABS':
                w = '%s = std::fabs(%s);' % (f(1), f(1))
            elif op == 'SIGN':
                w = '%s = sign(%s);' % (f(1), f(1))
            elif op == 'INVSQRT':
                w = '%s = invsqrt(%s);' % (f(1), f(1))
            elif op == 'FXCH':
                w = '{ const double t = %s; %s = %s; %s = t; }' % (f(1), f(1), f(2), f(2))
            elif op == 'POP_FPSTACK':
                f(1)
                nd = d - 1
                w = ''
            elif op == 'FCALL':
                callee = sec.blocks[int(a[0][1:])]
                self.block(callee)
                w = '{ const ret r = %s(s, wtp); p1 = r.p1;' % self.block_name(callee)
                if callee.fp_out:
                    w += ' f%d = r.f;' % d
                    nd = d + 1
                w += ' }'
            elif op == 'BOOLTOFP':
                nd = d + 1
                w = 'f%d = p1 ? 1.0 : 0.0;' % d
            elif op == 'FPTOBOOL':
                w = 'p1 = std::fabs(%s) >= %s ? yes : nullptr;' % (f(1), CLOSE)
                nd = d - 1
            elif op == 'FPTOBOOL_REV':
                w = 'p1 = std::fabs(%s) < %s ? yes : nullptr;' % (f(1), CLOSE)
                nd = d - 1
            elif op == 'CFUNC_1PDD':
                name = a[0][2:]
                if name not in MATH:
                    raise Bad('math function ' + name)
                w = '%s = %s;' % (f(1), MATH[name].format(f(1)))
            elif op == 'CFUNC_2PDD':
                name = a[0][2:]
                if name not in MATH2:
                    raise Bad('math function ' + name)
                w = '%s = %s;' % (f(2), MATH2[name].format(f(2), f(1)))
                nd = d - 1
            elif op == 'CFUNC_2PDDS':
                name = a[0][2:]
                if name not in MATH2:
                    raise Bad('math function ' + name)
                w = '*p2 = %s; p1 = p2;' % MATH2[name].format('*p2', f(1))
                nd = d - 1
            elif op == 'MEGABUF':
                w = 'p1 = megabuf(RAM, %s);' % f(1)
                nd = d - 1
            elif op == 'GMEGABUF':
                w = 'p1 = gmegabuf(X[%s], %s);' % (a[0][1:], f(1))
                nd = d - 1
            elif op in ('GENERIC1PARM', 'GENERIC2PARM', 'GENERIC3PARM'):
                n = int(op[7])
                args = ', '.join(['p3', 'p2', 'p1'][3 - n:])
                w = 'p1 = ((gen%d_t)X[%s])((void *)X[%s], %s);' % (n, a[1][1:], a[0][1:], args)
            elif op in ('GENERIC1PARM_RETD', 'GENERIC2PARM_RETD', 'GENERIC3PARM_RETD'):
                n = int(op[7])
                args = ', '.join(['p3', 'p2', 'p1'][3 - n:])
                nd = d + 1
                w = 'f%d = ((gen%dd_t)X[%s])((void *)X[%s], %s);' % (d, n, a[1][1:], a[0][1:], args)
            elif op == 'GENERIC2XPARM_RETD':
                nd = d + 1
                w = 'f%d = ((gen2xd_t)X[%s])((void *)X[%s], (void *)X[%s], p2, p1);' % (d, a[2][1:], a[0][1:], a[1][1:])
            else:
                raise Bad('%s B%d @%d: no translation of %s' % (sec.tag, b.index, off, op))

            if w:
                out.append(w)
            fp_max = max(fp_max, d, nd)
            stk_max = max(stk_max, e, ne)
            if min(nd, ne) < 0:
                raise Bad('%s B%d @%d: stack underflow' % (sec.tag, b.index, off))
            state = (nd, ne) if falls else None

        if state is not None or fp_out is None:
            raise Bad('%s B%d: does not end with a return' % (sec.tag, b.index))
        b.fp_out, b.lines, b.fp_max, b.stk_max = fp_out, out, fp_max, stk_max

    def block_name(self, b):
        return '%s_b%d' % (b.sec.tag, b.index)

    def emit(self):
        mod = self.mod
        ident = re.sub(r'\W', '_', re.sub(r'\.jsfx$', '', mod['name']))
        body = []
        ordered = []
        for sec in mod['sections']:
            for b in sec.blocks:
                self.block(b)
            for b in sec.blocks:
                if b.index:
                    body.append('static ret %s(ysfx_aot_inst_t *s, double *&wtp);' % self.block_name(b))
        for sec in mod['sections']:
            for b in reversed(sec.blocks):
                ordered.append(b)
        for b in ordered:
            if b.index:
                body.append('\nstatic ret %s(ysfx_aot_inst_t *s, double *&wtp)\n{' % self.block_name(b))
            else:
                body.append('\nstatic void %s(ysfx_aot_inst_t *s)\n{' % self.block_name(b))
                body.append('    double *wtp = nullptr;')
            text = '\n'.join(b.lines)
            for name, decl in (('V', 'double **const V = s->v;'), ('C', 'double *const C = s->c;'),
                               ('X', 'const uintptr_t *const X = s->x;'), ('RAM', 'double **const RAM = s->ram;')):
                if re.search(r'\b%s\b' % name, text):
                    body.append('    ' + decl)
            body.append('    double *p1 = nullptr, *p2 = nullptr, *p3 = nullptr;')
            if b.fp_max:
                body.append('    double %s;' % ', '.join('f%d = 0' % i for i in range(b.fp_max)))
            if b.stk_max:
                body.append('    enum { N = %d };\n    slot stk[N];' % b.stk_max)
            body.append('    (void)p1; (void)p2; (void)p3; (void)wtp;')
            body.extend('    ' + l for l in b.lines)
            body.append('}')

        head = ['// Generated by jsfx_gen.py from %s. Do not edit.' % mod['name'],
                '#include "jsfx_aot_rt.h"', '', 'namespace {', 'using namespace jsfx_aot;', '']
        if self.consts:
            ks = sorted(self.consts.items(), key=lambda kv: kv[1])
            head.append('static const double K[] = {%s};\n' % ', '.join(self.literal(bits) for bits, _ in ks))

        tail = ['']
        inits = [s for s in mod['sections'] if s.kind == 'init']
        tail.append('static const ysfx_aot_code_t inits[] = {%s};' %
                    ', '.join('nullptr' if s.empty else self.block_name(s.blocks[0]) for s in inits))
        tail.append('} // namespace\n')

        def one(kind):
            for s in mod['sections']:
                if s.kind == kind and not s.empty:
                    return self.block_name(s.blocks[0])
            return 'nullptr'

        tail.append('extern const ysfx_aot_module_t jsfx_aot_%s;' % ident)
        tail.append('const ysfx_aot_module_t jsfx_aot_%s = {' % ident)
        tail.append('    "%s", UINT64_C(0x%s), %d, %d, %d,' % (mod['name'], mod['hash'], mod['nvars'], mod['ncells'], mod['nraw']))
        tail.append('    %d, inits, %s, %s, %s,' % (len(inits), one('slider'), one('block'), one('sample')))
        tail.append('};')
        return '\n'.join(head + body + tail) + '\n'


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    try:
        text = Gen(parse(sys.argv[1])).emit()
    except Bad as e:
        sys.exit('%s: %s' % (sys.argv[1], e))
    with open(sys.argv[2], 'w') as out:
        out.write(text)


if __name__ == '__main__':
    main()
