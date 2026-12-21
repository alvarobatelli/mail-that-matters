import unittest

from tests import SCRIPTS  # noqa: F401  (puts the package on sys.path)

from mail_that_matters import names, secrets_store


class AccountNameTest(unittest.TestCase):
    def test_sixty_four_characters_is_the_longest_usable_name(self):
        self.assertTrue(names.is_usable_account_name("a" * 64))
        self.assertFalse(names.is_usable_account_name("a" * 65))
        self.assertTrue(names.is_usable_account_name("a" * 63 + "b"))

    def test_the_message_for_a_long_name_states_the_limit(self):
        self.assertIn("64", names.unusable_name_message("a" * 65))

    def test_the_secret_store_refuses_a_name_over_the_limit(self):
        with self.assertRaises(ValueError):
            secrets_store.get_password("a" * 65)


if __name__ == "__main__":
    unittest.main()
