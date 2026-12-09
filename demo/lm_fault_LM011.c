/* Liquid mixer controller. See lm.h. */
#include "lm.h"

static lm_inputs prev;          /* inputs at the previous step (all false at start) */
static bool valve_0_on;         /* LM-001 / LM-002 / LM-009 */
static bool fill_tank_1;        /* LM-003: open valve 1 after level 1, until emergency */
static bool stirring;           /* LM-006: stir after level 2, until 60 s timer or emergency */
static bool drain;              /* LM-008: open valve 2 after 60 s timer, until 120 s timer or emergency */

void lm_reset(void)
{
    lm_inputs zero = {0};
    prev = zero;
    valve_0_on = false;
    fill_tank_1 = false;
    stirring = false;
    drain = false;
}

void lm_step(const lm_inputs *in, lm_outputs *out)
{
    /* FRET "when X" triggers on the step where X becomes true. */
    bool start_rise     = in->start_button       && !prev.start_button;
    bool emergency_rise = in->emergency_button   && !prev.emergency_button;
    bool level_1_rise   = in->liquid_level_1     && !prev.liquid_level_1;
    bool level_2_rise   = in->liquid_level_2     && !prev.liquid_level_2;
    bool t60_rise       = in->timer_60sec_expire && !prev.timer_60sec_expire;

    /* Valve 0: open on start (if tank not at level 1), close at level 1 or emergency. */
    if (start_rise && !in->liquid_level_1) {
        valve_0_on = true;                                   /* LM-001 */
    }
    if (level_1_rise || emergency_rise) {
        valve_0_on = false;                                  /* LM-002, LM-009 */
    }

    /* Valve 1: after level 1 is reached, until emergency; closed at level 2. */
    if (level_1_rise && !in->emergency_button) {
        fill_tank_1 = true;                                  /* LM-003 */
    }
    if (in->emergency_button) {
        fill_tank_1 = false;                                 /* LM-003 stop, LM-010 */
    }

    /* Stirring motor: after level 2, until 60 s timer expires or emergency. */
    if (level_2_rise && !(in->timer_60sec_expire || in->emergency_button)) {
        stirring = true;                                     /* LM-006 */
    }
    if (in->timer_60sec_expire || in->emergency_button) {
        stirring = false;                                    /* LM-006 stop, LM-012 */
    }

    /* Valve 2: after 60 s timer expires, until 120 s timer expires or emergency. */
    if (t60_rise && !(in->timer_120sec_expire || in->emergency_button)) {
        drain = true;                                        /* LM-008 */
    }
    if (in->timer_120sec_expire) {   /* SEEDED FAULT: emergency missing */
        drain = false;                                       /* LM-008 stop, LM-011 */
    }

    out->valve_0            = valve_0_on;
    out->valve_1            = fill_tank_1 && !in->liquid_level_2;   /* LM-003, LM-004 */
    out->valve_2            = drain;
    out->stirring_motor     = stirring;
    out->timer_60sec_start  = level_2_rise;                  /* LM-005 */
    out->timer_120sec_start = t60_rise;                      /* LM-007 */

    prev = *in;
}
