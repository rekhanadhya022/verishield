/* Liquid mixer controller: target software for VeriShield.
 *
 * Written by the VeriShield team from the 12 requirements in NASA FRET's
 * Liquid Mixer case study (tools/fret/caseStudies/LiquidMixer). FRET ships
 * the requirements but no implementation, so this file is the "code under
 * test" for the requirement-code check.
 */
#ifndef LM_H
#define LM_H

#include <stdbool.h>

typedef struct {
    bool start_button;
    bool emergency_button;
    bool liquid_level_1;
    bool liquid_level_2;
    bool timer_60sec_expire;
    bool timer_120sec_expire;
} lm_inputs;

typedef struct {
    bool valve_0;
    bool valve_1;
    bool valve_2;
    bool stirring_motor;
    bool timer_60sec_start;
    bool timer_120sec_start;
} lm_outputs;

void lm_reset(void);
void lm_step(const lm_inputs *in, lm_outputs *out);

#endif
