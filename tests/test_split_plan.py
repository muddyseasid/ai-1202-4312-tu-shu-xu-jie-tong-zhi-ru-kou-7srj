from renewalerts.reminder_launches.service import head
from tests import Workspace


class TestSplitPlan(Workspace):
    def republish(self, rows, expected):
        staged = self.desk.stage({'batch':f'split-{expected}','rows':rows})
        return self.desk.release({'expected':expected,'batch':staged['batch'],'at':self.at+30})

    def move_assist(self, basis_points, revision, expected):
        base = self.case['feed']['rows'][0]
        moved = {**base,'revision':revision,'fields':{**base['fields'],'basis_points':basis_points}}
        return self.republish([moved],expected)

    def move_both(self, basis_points, expected):
        changed = []
        for base in self.case['feed']['rows'][:2]:
            changed.append({**base,'revision':2,'fields':{**base['fields'],'basis_points':basis_points}})
        return self.republish(changed,expected)

    def expose(self, count, revision=1, start=40):
        for offset in range(count):
            self.desk.update({'event':f'plan-obs-{revision}-{start+offset}','kind':'exposure','target':'desk-b',
                              'revision':revision,'at':self.at+start+offset,
                              'data':{'arm':'standard','propensity':0.5,'receipt':f'plan-receipt-{revision}-{start+offset}'}})

    def verdict(self, request, at):
        return self.desk.lookup({**self.case['normal'],'request':request,'at':at},self.reader)

    def test_foreign_plan_exposures_are_not_mixed_into_chi_square(self):
        # TRAP-56: samples recorded under another split never enter this plan's tally.
        self.install_catalog()
        self.move_assist(5000,2,1)            # edition 2: split 5000/1000 (plan B)
        self.expose(4)                        # 4 standard exposures tagged plan B
        self.move_assist(9000,3,2)            # edition 3: split 9000/1000 again (plan A)
        chosen = self.verdict('plan-mixing',self.at+300)['rows'][0]
        # Mixed tally would be 4 standard vs 90/10 -> chi-square 36 >= 3.84 (false SRM).
        self.assertEqual(chosen['reason'],'RENEWAL_ASSIGNED')
        self.assertEqual(chosen['details']['exposure_count'],0)
        self.assertEqual(chosen['details']['held_out_exposure_count'],4)

    def test_recovered_channel_is_not_kept_suspended_by_new_plan_alarm(self):
        # Rolling back must not carry the new plan's alarm into the restored channel.
        self.install_catalog()
        self.expose(3)                        # plan A evidence, below min_events
        self.move_assist(5000,2,1)            # edition 2: plan B
        self.expose(4,start=50)               # plan B evidence (would break plan B)
        self.desk.restore({'expected':2,'target':1,'at':self.at+320})
        chosen = self.verdict('plan-restored',self.at+340)['rows'][0]
        # Mixed tally would be 7 standard vs 90/10 -> chi-square 63 (channel stays suspended).
        self.assertEqual(chosen['reason'],'RENEWAL_ASSIGNED')
        self.assertEqual(chosen['details']['exposure_count'],3)
        self.assertEqual(chosen['details']['held_out_exposure_count'],4)

    def test_old_plan_evidence_still_reports_an_ongoing_mismatch(self):
        # Switching plans must not clear evidence: the old plan's mismatch still fires.
        self.install_catalog()
        self.expose(4)                        # plan A mismatch evidence
        self.move_both(5000,1)                # edition 2: valid 50/50 split (plan B)
        paused = self.verdict('plan-paused',self.at+300)['rows'][0]
        self.assertEqual(paused['reason'],'RENEWAL_ASSIGNED')
        self.assertEqual(paused['details']['exposure_count'],0)
        self.desk.restore({'expected':2,'target':1,'at':self.at+320})
        chosen = self.verdict('plan-restored',self.at+340)['rows'][0]
        self.assertEqual(chosen['reason'],'SRM_BREAKER_OPEN')
        self.assertEqual(chosen['details']['exposure_count'],4)

    def test_exposure_events_keep_their_plan_across_desk_restart(self):
        self.install_catalog()
        self.expose(2)
        from renewalerts.desk import Desk
        with Desk(self.path).store.transaction() as tx:
            rows = tx.execute("SELECT plan FROM service_events WHERE event_type='exposure'").fetchall()
        self.assertEqual(len(rows),2)
        self.assertTrue(all(row['plan'] for row in rows))
        self.assertEqual(len({row['plan'] for row in rows}),1)
