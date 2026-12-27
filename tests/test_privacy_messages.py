import unittest

from workmesh.privacy import public_note


class PrivateMessages(unittest.TestCase):
    def test_declared_free_text_rejects_common_personal_data_shapes(self):
        for sample in [
            "Contraseña: ejemplo",
            "contraseña = prueba",
            "código de acceso: 123456",
            "Test +1 (202) 555-0163",
            "Llamar 202-555-0118",
            "Teléfono 123456789",
            "Customer A, 123 Example Street, Testville",
            "Casa 2500 N. Example Ave",
            "352 Example Way",
            "Dirección: calle de prueba 85",
            "Avenida Ejemplo 10, 3º B",
        ]:
            with self.subTest(sample=sample), self.assertRaises(ValueError):
                public_note(sample)

    def test_common_engineering_numbers_are_accepted(self):
        for sample in [
            "2026-06-01",
            "PR #123",
            "IPv4 127.0.0.1",
            "v1.11.7",
            "100 tests",
            "Handle 3 cases the same way",
            "Epoch 1735280000",
            "auth password validation",
            "Formatear la dirección",
            "ADR-2026-010",
        ]:
            self.assertEqual(public_note(sample), sample)
